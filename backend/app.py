import atexit
import math
import os
import re
import tempfile
import threading

from flask import Flask, jsonify, request
from flask_cors import CORS

from algorithms import calculate_request_priority_score
from database import DB_PATH, get_db_connection
from engines.system import ResourceEngineSystem

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": "*"}})

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_STORAGE_DIR = os.path.join(BACKEND_DIR, "storage")

_engine_lock = threading.Lock()
_engine_system = None
_engine_key = None

RISK_TIERS = {"high": "High", "moderate": "Moderate", "low": "Low"}
URGENCY_LEVELS = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
SEVERITY_LEVELS = {"critical": "Critical", "severe": "Severe", "moderate": "Moderate", "minor": "Minor"}
STOCK_STATUSES = {"available": "Available", "low stock": "Low Stock", "critical": "Critical"}
REQUEST_STATUSES = {
    "pending": "Pending",
    "approved": "Approved",
    "rejected": "Rejected",
    "dispatched": "Dispatched",
}
VERIFICATION_STATUSES = {"unverified": "Unverified", "verified": "Verified", "resolved": "Resolved"}

DISTRICT_COLUMNS = """
    d.district_id,
    d.district_name,
    d.state_id,
    s.state_name,
    d.dfsi_score,
    d.population,
    d.human_fatality_total,
    d.human_injured_total,
    d.mean_flood_duration_days,
    d.percent_flooded_area,
    d.permanent_water_percent,
    d.corrected_flooded_area,
    d.risk_score,
    d.risk_tier
"""


def resolve_storage_dir(active_db):
    custom_storage = app.config.get("STORAGE_DIR")
    if custom_storage:
        return custom_storage
    if os.path.abspath(active_db) != os.path.abspath(DB_PATH):
        db_tag = os.path.splitext(os.path.basename(active_db))[0]
        return os.path.join(tempfile.gettempdir(), f"drt_storage_{db_tag}")
    return DEFAULT_STORAGE_DIR


def get_engine_system():
    global _engine_system, _engine_key

    active_db = app.config.get("DATABASE") or DB_PATH
    active_storage = resolve_storage_dir(active_db)
    capacity = int(app.config.get("ENGINE_CAPACITY", 100))
    key = (os.path.abspath(active_db), os.path.abspath(active_storage), capacity)

    with _engine_lock:
        if _engine_system is not None and _engine_key == key:
            return _engine_system

        if _engine_system is not None:
            _engine_system.stop()
            _engine_system = None

        port = app.config.get("TCP_PORT")
        if port is None:
            port = 0 if app.config.get("TESTING") else 5050

        system = ResourceEngineSystem(
            db_path=active_db,
            storage_dir=active_storage,
            capacity=capacity,
            host=app.config.get("TCP_HOST", "127.0.0.1"),
            port=port,
            snapshot_interval=int(app.config.get("SNAPSHOT_INTERVAL", 50)),
        )
        system.start()
        _engine_system = system
        _engine_key = key
        return _engine_system


def shutdown_engine_system():
    global _engine_system, _engine_key
    with _engine_lock:
        if _engine_system is not None:
            _engine_system.stop()
            _engine_system = None
            _engine_key = None


atexit.register(shutdown_engine_system)


def get_db():
    return get_db_connection(app.config.get("DATABASE"))


def compute_stock_status(available_qty, total_qty):
    if total_qty <= 0 or available_qty <= 0:
        return "Critical"
    ratio = available_qty / total_qty
    if ratio < 0.10:
        return "Critical"
    if ratio <= 0.25:
        return "Low Stock"
    return "Available"


def is_valid_phone(phone_str):
    if not phone_str or not isinstance(phone_str, str):
        return False
    phone = phone_str.strip()
    digits = re.sub(r"\D", "", phone)
    if not 10 <= len(digits) <= 15:
        return False
    return bool(re.match(r"^[\+]?[0-9\-\s\(\)\.]{10,20}$", phone))


def missing_field(data, fields):
    for field in fields:
        val = data.get(field)
        if val is None or (isinstance(val, str) and not val.strip()):
            return field
    return None


@app.errorhandler(404)
def not_found(error):
    return jsonify({
        "error": "The requested endpoint or resource was not found.",
        "status_code": 404
    }), 404


@app.errorhandler(500)
def internal_error(error):
    return jsonify({
        "error": "An internal server error occurred.",
        "status_code": 500
    }), 500


@app.route("/api/health", methods=["GET"])
def health_check():
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT 1 AS ok;")
        row = cursor.fetchone()
        return jsonify({
            "status": "healthy",
            "message": "Disaster Resource Tracker Backend API is online.",
            "database": "connected" if row and row["ok"] == 1 else "error"
        }), 200
    except Exception as e:
        return jsonify({"status": "unhealthy", "error": str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/stats", methods=["GET"])
def get_stats():
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT
                COUNT(*) AS total_disasters,
                COALESCE(SUM(human_fatality), 0) AS total_fatalities,
                COALESCE(SUM(human_injured), 0) AS total_injured
            FROM flood_events;
        """)
        event_stats = dict(cursor.fetchone())

        cursor.execute("SELECT COUNT(*) AS total_districts FROM districts;")
        total_districts = cursor.fetchone()["total_districts"]

        cursor.execute("SELECT COUNT(*) AS total_states FROM states;")
        total_states = cursor.fetchone()["total_states"]

        cursor.execute("""
            SELECT risk_tier, COUNT(*) AS count
            FROM districts
            GROUP BY risk_tier;
        """)
        risk_dist = {"High": 0, "Moderate": 0, "Low": 0}
        for row in cursor.fetchall():
            risk_dist[row["risk_tier"]] = row["count"]

        cursor.execute("""
            SELECT
                COALESCE(SUM(total_quantity), 0) AS total_quantity,
                COALESCE(SUM(available_quantity), 0) AS available_quantity,
                COALESCE(SUM(allocated_quantity), 0) AS allocated_quantity,
                COUNT(*) AS total_resource_types
            FROM resources;
        """)
        res_stats = dict(cursor.fetchone())

        cursor.execute("SELECT COUNT(*) AS pending FROM resource_requests WHERE status = 'Pending';")
        pending_requests = cursor.fetchone()["pending"]

        cursor.execute("SELECT COUNT(*) AS incidents FROM reported_incidents;")
        reported_incidents = cursor.fetchone()["incidents"]

        cursor.execute("""
            SELECT main_cause, COUNT(*) AS count
            FROM flood_events
            WHERE main_cause IS NOT NULL AND main_cause != 'Unspecified'
            GROUP BY main_cause
            ORDER BY count DESC
            LIMIT 5;
        """)
        top_causes = [dict(row) for row in cursor.fetchall()]

        cursor.execute("""
            SELECT event_id, uei, start_date, end_date, state_name,
                   districts_mentioned, main_cause, human_fatality
            FROM flood_events
            ORDER BY event_id DESC
            LIMIT 5;
        """)
        recent_events = [dict(row) for row in cursor.fetchall()]

        return jsonify({
            "total_disasters": event_stats["total_disasters"],
            "total_fatalities": event_stats["total_fatalities"],
            "total_injured": event_stats["total_injured"],
            "total_districts": total_districts,
            "total_states": total_states,
            "risk_distribution": risk_dist,
            "resources": res_stats,
            "pending_requests_count": pending_requests,
            "reported_incidents_count": reported_incidents,
            "top_causes": top_causes,
            "recent_events": recent_events
        }), 200
    except Exception as e:
        return jsonify({"error": f"Failed to calculate statistics: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/states", methods=["GET"])
def get_states():
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                s.state_id,
                s.state_name,
                COUNT(d.district_id) AS district_count
            FROM states s
            LEFT JOIN districts d ON s.state_id = d.state_id
            GROUP BY s.state_id, s.state_name
            ORDER BY s.state_name ASC;
        """)
        states = [dict(row) for row in cursor.fetchall()]
        return jsonify({"states": states, "total": len(states)}), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch states: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/districts", methods=["GET"])
def get_districts():
    conn = None
    try:
        state_id_param = request.args.get("state_id")
        risk_tier_param = request.args.get("risk_tier")
        search_param = request.args.get("search")

        state_id = None
        if state_id_param:
            try:
                state_id = int(state_id_param)
            except ValueError:
                return jsonify({"error": "Invalid state_id parameter. Must be an integer."}), 400

        risk_tier = None
        if risk_tier_param:
            risk_tier = RISK_TIERS.get(risk_tier_param.strip().lower())
            if not risk_tier:
                return jsonify({
                    "error": "Invalid risk_tier parameter. Allowed values: High, Moderate, Low."
                }), 400

        query = f"""
            SELECT {DISTRICT_COLUMNS}
            FROM districts d
            JOIN states s ON d.state_id = s.state_id
            WHERE 1=1
        """
        params = []

        if state_id is not None:
            query += " AND d.state_id = ?"
            params.append(state_id)

        if risk_tier is not None:
            query += " AND d.risk_tier = ?"
            params.append(risk_tier)

        if search_param and search_param.strip():
            term = f"%{search_param.strip()}%"
            query += " AND (d.district_name LIKE ? OR s.state_name LIKE ?)"
            params.extend([term, term])

        query += " ORDER BY d.risk_score DESC, d.district_name ASC;"

        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(query, params)
        districts = [dict(row) for row in cursor.fetchall()]

        return jsonify({"districts": districts, "count": len(districts)}), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch districts: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/districts/<int:district_id>", methods=["GET"])
def get_district_by_id(district_id):
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT {DISTRICT_COLUMNS}
            FROM districts d
            JOIN states s ON d.state_id = s.state_id
            WHERE d.district_id = ?;
        """, (district_id,))
        row = cursor.fetchone()

        if not row:
            return jsonify({"error": f"District with ID {district_id} was not found."}), 404

        return jsonify(dict(row)), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch district profile: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/disasters", methods=["GET"])
def get_disasters():
    conn = None
    try:
        try:
            page = int(request.args.get("page", 1))
            if page < 1:
                return jsonify({"error": "Page parameter must be an integer >= 1."}), 400
        except ValueError:
            return jsonify({"error": "Invalid page parameter. Must be an integer."}), 400

        try:
            limit = int(request.args.get("limit", 25))
            if limit < 1 or limit > 100:
                return jsonify({"error": "Limit parameter must be an integer between 1 and 100."}), 400
        except ValueError:
            return jsonify({"error": "Invalid limit parameter. Must be an integer."}), 400

        offset = (page - 1) * limit

        state_filter = request.args.get("state")
        year_filter = request.args.get("year")
        cause_filter = request.args.get("cause")
        search_filter = request.args.get("search")

        clauses = ["1=1"]
        params = []

        if state_filter and state_filter.strip():
            clauses.append("state_name LIKE ?")
            params.append(f"%{state_filter.strip()}%")

        if year_filter and year_filter.strip():
            clauses.append("(start_date LIKE ? OR uei LIKE ?)")
            year_term = f"%{year_filter.strip()}%"
            params.extend([year_term, year_term])

        if cause_filter and cause_filter.strip():
            clauses.append("main_cause LIKE ?")
            params.append(f"%{cause_filter.strip()}%")

        if search_filter and search_filter.strip():
            term = f"%{search_filter.strip()}%"
            clauses.append(
                "(state_name LIKE ? OR districts_mentioned LIKE ? OR main_cause LIKE ? "
                "OR description LIKE ? OR uei LIKE ?)"
            )
            params.extend([term] * 5)

        where_sql = " AND ".join(clauses)

        conn = get_db()
        cursor = conn.cursor()

        cursor.execute(f"SELECT COUNT(*) AS total FROM flood_events WHERE {where_sql};", params)
        total_records = cursor.fetchone()["total"]
        total_pages = math.ceil(total_records / limit) if total_records > 0 else 1

        cursor.execute(f"""
            SELECT
                event_id,
                uei,
                start_date,
                end_date,
                duration_days,
                main_cause,
                state_name,
                districts_mentioned,
                human_fatality,
                human_injured,
                human_displaced,
                animal_fatality,
                description,
                extent_of_damage,
                event_source
            FROM flood_events
            WHERE {where_sql}
            ORDER BY event_id ASC
            LIMIT ? OFFSET ?;
        """, params + [limit, offset])
        disasters = [dict(row) for row in cursor.fetchall()]

        return jsonify({
            "page": page,
            "limit": limit,
            "total_records": total_records,
            "total_pages": total_pages,
            "disasters": disasters
        }), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch disaster records: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/disasters/<int:event_id>", methods=["GET"])
def get_disaster_by_id(event_id):
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                event_id,
                uei,
                start_date,
                end_date,
                duration_days,
                main_cause,
                state_name,
                districts_mentioned,
                human_fatality,
                human_injured,
                human_displaced,
                animal_fatality,
                description,
                extent_of_damage,
                event_source,
                district_lgd_codes,
                state_codes
            FROM flood_events
            WHERE event_id = ?;
        """, (event_id,))
        row = cursor.fetchone()

        if not row:
            return jsonify({
                "error": f"Flood disaster record with ID {event_id} was not found."
            }), 404

        return jsonify(dict(row)), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch disaster detail: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/trends", methods=["GET"])
def get_trends():
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                id,
                year,
                lives_lost,
                cattle_lost,
                houses_damaged,
                cropped_area_affected_lakh_ha
            FROM annual_impact
            ORDER BY id ASC;
        """)
        trends = [dict(row) for row in cursor.fetchall()]

        peak_lives = max(trends, key=lambda t: t["lives_lost"]) if trends else None
        peak_houses = max(trends, key=lambda t: t["houses_damaged"]) if trends else None

        return jsonify({
            "trends": trends,
            "total_years": len(trends),
            "summary": {
                "total_lives_lost": sum(t["lives_lost"] for t in trends),
                "total_cattle_lost": sum(t["cattle_lost"] for t in trends),
                "total_houses_damaged": sum(t["houses_damaged"] for t in trends),
                "total_cropped_area_lakh_ha": round(
                    sum(t["cropped_area_affected_lakh_ha"] for t in trends), 2
                ),
                "peak_lives_lost_year": peak_lives["year"] if peak_lives else None,
                "peak_houses_damaged_year": peak_houses["year"] if peak_houses else None
            }
        }), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch annual trends: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/resources", methods=["GET"])
def get_resources():
    try:
        category = request.args.get("category", "").strip()
        status_param = request.args.get("status", "").strip()
        search = request.args.get("search", "").strip()

        status = None
        if status_param:
            status = STOCK_STATUSES.get(status_param.lower())
            if not status:
                return jsonify({
                    "error": "Invalid status parameter. Allowed values: Available, Low Stock, Critical."
                }), 400

        engine = get_engine_system()
        resp = engine.client.search(
            filters={
                "category": category,
                "status": status or "",
                "search": search,
            }
        )

        if resp.get("status") != "OK":
            return jsonify({
                "error": resp.get("error", "Failed to fetch resources.")
            }), resp.get("code", 500)

        return jsonify(resp["data"]), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch resources: {str(e)}"}), 500


@app.route("/api/resources/<int:resource_id>", methods=["GET"])
def get_resource_by_id(resource_id):
    try:
        engine = get_engine_system()
        resp = engine.client.search(resource_id=str(resource_id))
        if resp.get("status") != "OK":
            return jsonify({
                "error": resp.get("error", f"Resource with ID {resource_id} was not found.")
            }), resp.get("code", 404)
        return jsonify({"resource": resp["data"]}), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch resource: {str(e)}"}), 500


@app.route("/api/resources", methods=["POST"])
def add_resource():
    conn = None
    try:
               data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be a valid JSON object."}), 400

        missing = missing_field(
            data, ["resource_name", "category", "unit", "total_quantity", "warehouse_location"]
        )
        if missing:
            return jsonify({"error": f"Missing required field: '{missing}'."}), 400

        try:
            total_qty = int(data["total_quantity"])
            if total_qty < 0:
                return jsonify({"error": "total_quantity must be a non-negative integer."}), 400
        except (ValueError, TypeError):
            return jsonify({"error": "total_quantity must be a valid integer."}), 400

        if data.get("available_quantity") is None:
            available_qty = total_qty
        else:
            try:
                available_qty = int(data["available_quantity"])
                if available_qty < 0:
                    return jsonify({"error": "available_quantity must be a non-negative integer."}), 400
                if available_qty > total_qty:
                    return jsonify({"error": "available_quantity cannot exceed total_quantity."}), 400
            except (ValueError, TypeError):
                return jsonify({"error": "available_quantity must be a valid integer."}), 400

        allocated_qty = total_qty - available_qty
        status = compute_stock_status(available_qty, total_qty)
        name = data["resource_name"].strip()
        category = data["category"].strip()
        unit = data["unit"].strip()
        warehouse = data["warehouse_location"].strip()

        engine = get_engine_system()
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO resources (
                resource_name, category, unit, total_quantity, available_quantity,
                allocated_quantity, warehouse_location, status, is_demo_data
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0);
        """, (name, category, unit, total_qty, available_qty, allocated_qty, warehouse, status))
        new_id = cursor.lastrowid

        record = {
            "resource_id": new_id,
            "resource_name": name,
            "category": category,
            "unit": unit,
            "total_quantity": total_qty,
            "available_quantity": available_qty,
            "allocated_quantity": allocated_qty,
            "warehouse_location": warehouse,
            "status": status,
            "is_demo_data": 0,
        }

        resp = engine.client.add(str(new_id), record)
        if resp.get("status") != "OK":
            conn.rollback()
            return jsonify({
                "error": resp.get("error", "Failed to persist resource.")
            }), resp.get("code", 500)

        try:
            conn.commit()
        except Exception:
            conn.rollback()
            engine.client.delete(str(new_id))
            raise

        return jsonify({
            "message": "Resource created successfully.",
            "resource": resp["data"]
        }), 201
    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({"error": f"Failed to create resource: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/resources/<int:resource_id>", methods=["PUT"])
@app.route("/api/resources/<int:resource_id>", methods=["PUT"])
def update_resource(resource_id):
    conn = None
    try:
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be a valid JSON object."}), 400

        engine = get_engine_system()
        conn = get_db()
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM resources WHERE resource_id = ?;", (resource_id,))
        existing = cursor.fetchone()
        if not existing:
            return jsonify({"error": f"Resource with ID {resource_id} was not found."}), 404

        current = dict(existing)

        name = data.get("resource_name", current["resource_name"])
        category = data.get("category", current["category"])
        unit = data.get("unit", current["unit"])
        location = data.get("warehouse_location", current["warehouse_location"])

        for label, value in (
            ("resource_name", name),
            ("category", category),
            ("unit", unit),
            ("warehouse_location", location),
        ):
            if isinstance(value, str) and not value.strip():
                return jsonify({"error": f"{label} cannot be empty."}), 400

        total_qty = current["total_quantity"]
        if "total_quantity" in data:
            try:
                total_qty = int(data["total_quantity"])
                if total_qty < 0:
                    return jsonify({"error": "total_quantity must be a non-negative integer."}), 400
            except (ValueError, TypeError):
                return jsonify({"error": "total_quantity must be a valid integer."}), 400

        available_qty = current["available_quantity"]
        if "available_quantity" in data:
            try:
                available_qty = int(data["available_quantity"])
                if available_qty < 0:
                    return jsonify({"error": "available_quantity must be a non-negative integer."}), 400
            except (ValueError, TypeError):
                return jsonify({"error": "available_quantity must be a valid integer."}), 400

        if available_qty > total_qty:
            return jsonify({
                "error": f"available_quantity ({available_qty}) cannot exceed total_quantity ({total_qty})."
            }), 400

        allocated_qty = total_qty - available_qty
        status = compute_stock_status(available_qty, total_qty)

        if isinstance(name, str):
            name = name.strip()
        if isinstance(category, str):
            category = category.strip()
        if isinstance(unit, str):
            unit = unit.strip()
        if isinstance(location, str):
            location = location.strip()

        updated = {
            "resource_name": name,
            "category": category,
            "unit": unit,
            "total_quantity": total_qty,
            "available_quantity": available_qty,
            "allocated_quantity": allocated_qty,
            "warehouse_location": location,
            "status": status,
        }

        cursor.execute("""
            UPDATE resources
            SET resource_name = ?,
                category = ?,
                unit = ?,
                total_quantity = ?,
                available_quantity = ?,
                allocated_quantity = ?,
                warehouse_location = ?,
                status = ?
            WHERE resource_id = ?;
        """, (name, category, unit, total_qty, available_qty, allocated_qty, location, status, resource_id))

        resp = engine.client.update(str(resource_id), updated)
        if resp.get("status") != "OK":
            conn.rollback()
            return jsonify({
                "error": resp.get("error", "Failed to update resource.")
            }), resp.get("code", 500)

        try:
            conn.commit()
        except Exception:
            conn.rollback()
            engine.client.update(str(resource_id), current)
            raise

        return jsonify({
            "message": "Resource updated successfully.",
            "resource": resp["data"]
        }), 200
    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({"error": f"Failed to update resource: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/resources/<int:resource_id>", methods=["DELETE"])
def delete_resource(resource_id):
    conn = None
    try:
        engine = get_engine_system()
        conn = get_db()
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM resources WHERE resource_id = ?;", (resource_id,))
        existing = cursor.fetchone()
        if not existing:
            return jsonify({"error": f"Resource with ID {resource_id} was not found."}), 404

        cursor.execute(
            "SELECT COUNT(*) AS count FROM resource_requests WHERE resource_id = ?;",
            (resource_id,)
        )
        ref_count = cursor.fetchone()["count"]

        if ref_count > 0:
            return jsonify({
                "error": (
                    f"Cannot delete resource with ID {resource_id} because it is "
                    f"referenced by {ref_count} existing resource request(s)."
                )
            }), 409

        cursor.execute("DELETE FROM resources WHERE resource_id = ?;", (resource_id,))

        resp = engine.client.delete(str(resource_id))
        if resp.get("status") != "OK":
            conn.rollback()
            return jsonify({
                "error": resp.get("error", "Failed to delete resource.")
            }), resp.get("code", 500)

        try:
            conn.commit()
        except Exception:
            conn.rollback()
            engine.client.add(str(resource_id), dict(existing))
            raise

        return jsonify({
            "message": f"Resource with ID {resource_id} was deleted successfully.",
            "resource_id": resource_id
        }), 200
    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({"error": f"Failed to delete resource: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/resources/request", methods=["POST"])
def submit_resource_request():
    conn = None
    try:
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be a valid JSON object."}), 400

        missing = missing_field(data, [
            "district_id", "resource_id", "requester_name",
            "requester_contact", "quantity_requested", "urgency_level",
        ])
        if missing:
            return jsonify({"error": f"Missing required field: '{missing}'."}), 400

        try:
            district_id = int(data["district_id"])
        except (ValueError, TypeError):
            return jsonify({"error": "district_id must be an integer."}), 400

        try:
            resource_id = int(data["resource_id"])
        except (ValueError, TypeError):
            return jsonify({"error": "resource_id must be an integer."}), 400

        try:
            quantity_requested = int(data["quantity_requested"])
            if quantity_requested <= 0:
                return jsonify({
                    "error": "quantity_requested must be a positive integer greater than 0."
                }), 400
        except (ValueError, TypeError):
            return jsonify({"error": "quantity_requested must be a valid integer."}), 400

        urgency_level = URGENCY_LEVELS.get(str(data["urgency_level"]).strip().lower())
        if not urgency_level:
            return jsonify({
                "error": "Invalid urgency_level. Allowed values: Critical, High, Medium, Low."
            }), 400

        reason_notes = data.get("reason_notes", "").strip() if data.get("reason_notes") else None

        conn = get_db()
        cursor = conn.cursor()

        cursor.execute(
            "SELECT district_id, district_name, risk_tier FROM districts WHERE district_id = ?;",
            (district_id,)
        )
        district_row = cursor.fetchone()
        if not district_row:
            return jsonify({"error": f"District with ID {district_id} was not found."}), 404

        engine = get_engine_system()
        lookup = engine.client.search(resource_id=str(resource_id))
        if lookup.get("status") == "OK":
            available_qty = lookup["data"]["available_quantity"]
        else:
            cursor.execute(
                "SELECT resource_id, resource_name, available_quantity "
                "FROM resources WHERE resource_id = ?;",
                (resource_id,)
            )
            resource_row = cursor.fetchone()
            if not resource_row:
                return jsonify({"error": f"Resource with ID {resource_id} was not found."}), 404
            available_qty = resource_row["available_quantity"]

        priority_score = calculate_request_priority_score(
            urgency_level=urgency_level,
            district_risk_tier=district_row["risk_tier"],
            quantity_requested=quantity_requested,
            available_quantity=available_qty
        )

        cursor.execute("""
            INSERT INTO resource_requests (
                district_id, resource_id, requester_name, requester_contact,
                quantity_requested, urgency_level, calculated_priority_score,
                status, reason_notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending', ?);
        """, (
            district_id,
            resource_id,
            data["requester_name"].strip(),
            data["requester_contact"].strip(),
            quantity_requested,
            urgency_level,
            priority_score,
            reason_notes
        ))
        conn.commit()
        new_request_id = cursor.lastrowid

        cursor.execute("""
            SELECT
                r.request_id,
                r.district_id,
                d.district_name,
                d.state_id,
                s.state_name,
                d.risk_tier AS district_risk_tier,
                r.resource_id,
                res.resource_name,
                res.unit AS resource_unit,
                r.requester_name,
                r.requester_contact,
                r.quantity_requested,
                r.urgency_level,
                r.calculated_priority_score,
                r.status,
                r.reason_notes,
                r.requested_at
            FROM resource_requests r
            JOIN districts d ON r.district_id = d.district_id
            JOIN states s ON d.state_id = s.state_id
            JOIN resources res ON r.resource_id = res.resource_id
            WHERE r.request_id = ?;
        """, (new_request_id,))
        created = dict(cursor.fetchone())

        return jsonify({
            "message": "Resource request submitted successfully.",
            "request": created
        }), 201
    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({"error": f"Failed to submit resource request: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/resources/requests", methods=["GET"])
def get_resource_requests():
    conn = None
    try:
        status_param = request.args.get("status")
        urgency_param = request.args.get("urgency")
        district_id_param = request.args.get("district_id")
        resource_id_param = request.args.get("resource_id")

        clauses = ["1=1"]
        params = []

        if status_param and status_param.strip():
            status = REQUEST_STATUSES.get(status_param.strip().lower())
            if not status:
                return jsonify({
                    "error": "Invalid status parameter. Allowed values: Pending, Approved, Rejected, Dispatched."
                }), 400
            clauses.append("r.status = ?")
            params.append(status)

        if urgency_param and urgency_param.strip():
            urgency = URGENCY_LEVELS.get(urgency_param.strip().lower())
            if not urgency:
                return jsonify({
                    "error": "Invalid urgency parameter. Allowed values: Critical, High, Medium, Low."
                }), 400
            clauses.append("r.urgency_level = ?")
            params.append(urgency)

        if district_id_param:
            try:
                clauses.append("r.district_id = ?")
                params.append(int(district_id_param))
            except ValueError:
                return jsonify({"error": "district_id must be an integer."}), 400

        if resource_id_param:
            try:
                clauses.append("r.resource_id = ?")
                params.append(int(resource_id_param))
            except ValueError:
                return jsonify({"error": "resource_id must be an integer."}), 400

        where_sql = " AND ".join(clauses)
        query = f"""
            SELECT
                r.request_id,
                r.district_id,
                d.district_name,
                d.state_id,
                s.state_name,
                d.risk_tier AS district_risk_tier,
                d.risk_score AS district_risk_score,
                r.resource_id,
                res.resource_name,
                res.category AS resource_category,
                res.unit AS resource_unit,
                res.available_quantity AS current_resource_available,
                r.requester_name,
                r.requester_contact,
                r.quantity_requested,
                r.urgency_level,
                r.calculated_priority_score,
                r.status,
                r.reason_notes,
                r.requested_at,
                r.reviewed_at,
                r.reviewed_by
            FROM resource_requests r
            JOIN districts d ON r.district_id = d.district_id
            JOIN states s ON d.state_id = s.state_id
            JOIN resources res ON r.resource_id = res.resource_id
            WHERE {where_sql}
            ORDER BY r.calculated_priority_score DESC, r.request_id ASC;
        """

        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(query, params)
        requests_list = [dict(row) for row in cursor.fetchall()]

        return jsonify({"requests": requests_list, "total": len(requests_list)}), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch resource requests: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/resources/requests/<int:request_id>/status", methods=["PUT"])
def review_resource_request(request_id):
    conn = None
    try:
        data = request.get_json(silent=True)

if not isinstance(data, dict):
    return jsonify({"error": "Request body must be a valid JSON object."}), 400

        status_raw = data.get("status")
        if not status_raw or not str(status_raw).strip():
            return jsonify({"error": "Missing required field: 'status'."}), 400

        decision = {"approved": "Approved", "rejected": "Rejected"}.get(
            str(status_raw).strip().lower()
        )
        if not decision:
            return jsonify({"error": "Invalid status. Allowed values: 'Approved' or 'Rejected'."}), 400

        reviewed_by = data.get("reviewed_by")
        if not reviewed_by or not str(reviewed_by).strip():
            return jsonify({"error": "Missing required field: 'reviewed_by'."}), 400
        reviewer = str(reviewed_by).strip()

        conn = get_db()
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM resource_requests WHERE request_id = ?;", (request_id,))
        row = cursor.fetchone()
        if not row:
            return jsonify({"error": f"Resource request with ID {request_id} was not found."}), 404

        req = dict(row)

        if req["status"] != "Pending":
            return jsonify({
                "error": f"Cannot review request {request_id}. It is already '{req['status']}'."
            }), 409

        if decision == "Rejected":
            cursor.execute("""
                UPDATE resource_requests
                SET status = 'Rejected',
                    reviewed_at = datetime('now'),
                    reviewed_by = ?
                WHERE request_id = ?;
            """, (reviewer, request_id))
            conn.commit()

            cursor.execute("SELECT * FROM resource_requests WHERE request_id = ?;", (request_id,))
            return jsonify({
                "message": f"Resource request {request_id} was rejected.",
                "request": dict(cursor.fetchone())
            }), 200

        res_id = req["resource_id"]
        qty = req["quantity_requested"]

        cursor.execute("SELECT * FROM resources WHERE resource_id = ?;", (res_id,))
        res_row = cursor.fetchone()
        if not res_row:
            return jsonify({"error": f"Associated resource with ID {res_id} was not found."}), 404

        res = dict(res_row)
        current_available = res["available_quantity"]
        current_allocated = res["allocated_quantity"]
        total_qty = res["total_quantity"]

        if current_available < qty:
            conn.rollback()
            return jsonify({
                "error": f"Insufficient inventory for approval. Available: {current_available}, Requested: {qty}."
            }), 422

        new_available = current_available - qty
        new_allocated = current_allocated + qty
        new_status = compute_stock_status(new_available, total_qty)

        cursor.execute("""
            UPDATE resources
            SET available_quantity = available_quantity - ?,
                allocated_quantity = allocated_quantity + ?,
                status = ?
            WHERE resource_id = ? AND available_quantity >= ?;
        """, (qty, qty, new_status, res_id, qty))

        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({
                "error": "Failed to allocate inventory due to concurrent stock modification. Please retry."
            }), 422

        cursor.execute("""
            UPDATE resource_requests
            SET status = 'Approved',
                reviewed_at = datetime('now'),
                reviewed_by = ?
            WHERE request_id = ? AND status = 'Pending';
        """, (reviewer, request_id))

        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({
                "error": "Failed to update request status. Request may have already been reviewed."
            }), 409

        engine = get_engine_system()
        resp = engine.client.update(
            str(res_id),
            {
                "available_quantity": new_available,
                "allocated_quantity": new_allocated,
                "status": new_status,
            },
        )
        if resp.get("status") != "OK":
            conn.rollback()
            return jsonify({
                "error": resp.get("error", "Failed to synchronize resource inventory.")
            }), resp.get("code", 500)

        try:
            conn.commit()
        except Exception:
            conn.rollback()
            engine.client.update(
                str(res_id),
                {
                    "available_quantity": current_available,
                    "allocated_quantity": current_allocated,
                    "status": res["status"],
                },
            )
            raise

        cursor.execute("SELECT * FROM resource_requests WHERE request_id = ?;", (request_id,))
        updated_req = dict(cursor.fetchone())

        cursor.execute("SELECT * FROM resources WHERE resource_id = ?;", (res_id,))
        updated_res = dict(cursor.fetchone())

        return jsonify({
            "message": f"Resource request {request_id} was successfully approved and inventory allocated.",
            "request": updated_req,
            "resource": updated_res
        }), 200
    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({"error": f"Failed to process request review: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/incidents/report", methods=["POST"])
def report_incident():
    conn = None
    try:
        data = request.get_json(silent=True)

if not isinstance(data, dict):
    return jsonify({"error": "Request body must be a valid JSON object."}), 400

        missing = missing_field(data, [
            "district_id", "reporter_name", "reporter_phone", "severity_level", "description",
        ])
        if missing:
            return jsonify({"error": f"Missing required field: '{missing}'."}), 400

        reporter_name = str(data["reporter_name"]).strip()
        if len(reporter_name) < 2:
            return jsonify({"error": "reporter_name must be at least 2 characters long."}), 400

        try:
            district_id = int(data["district_id"])
        except (ValueError, TypeError):
            return jsonify({"error": "district_id must be an integer."}), 400

        reporter_phone = str(data["reporter_phone"]).strip()
        if not is_valid_phone(reporter_phone):
            return jsonify({"error": "Invalid phone number format. Must contain 10 to 15 digits."}), 400

        severity_level = SEVERITY_LEVELS.get(str(data["severity_level"]).strip().lower())
        if not severity_level:
            return jsonify({
                "error": "Invalid severity_level. Allowed values: Critical, Severe, Moderate, Minor."
            }), 400

        try:
            estimated_affected = int(data.get("estimated_affected_people", 0))
            if estimated_affected < 0:
                return jsonify({
                    "error": "estimated_affected_people must be a non-negative integer."
                }), 400
        except (ValueError, TypeError):
            return jsonify({"error": "estimated_affected_people must be a valid integer."}), 400

        description = str(data["description"]).strip()
        if not description:
            return jsonify({"error": "description cannot be blank."}), 400

        disaster_type = str(data.get("disaster_type", "Flood")).strip() or "Flood"

        conn = get_db()
        cursor = conn.cursor()

        cursor.execute(
            "SELECT district_id, district_name, state_id FROM districts WHERE district_id = ?;",
            (district_id,)
        )
        if not cursor.fetchone():
            return jsonify({"error": f"District with ID {district_id} was not found."}), 404

        cursor.execute("""
            INSERT INTO reported_incidents (
                district_id, reporter_name, reporter_phone, disaster_type,
                severity_level, estimated_affected_people, description,
                verification_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Unverified');
        """, (
            district_id,
            reporter_name,
            reporter_phone,
            disaster_type,
            severity_level,
            estimated_affected,
            description
        ))
        conn.commit()
        new_incident_id = cursor.lastrowid

        cursor.execute("""
            SELECT
                i.incident_id,
                i.district_id,
                d.district_name,
                d.state_id,
                s.state_name,
                i.reporter_name,
                i.reporter_phone,
                i.disaster_type,
                i.severity_level,
                i.estimated_affected_people,
                i.description,
                i.reported_at,
                i.verification_status
            FROM reported_incidents i
            LEFT JOIN districts d ON i.district_id = d.district_id
            LEFT JOIN states s ON d.state_id = s.state_id
            WHERE i.incident_id = ?;
        """, (new_incident_id,))
        created = dict(cursor.fetchone())

        return jsonify({
            "message": "Disaster incident reported successfully.",
            "incident": created
        }), 201
    except Exception as e:
        if conn:
            conn.rollback()
        return jsonify({"error": f"Failed to report incident: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/api/incidents", methods=["GET"])
def get_incidents():
    conn = None
    try:
        severity_param = request.args.get("severity_level")
        status_param = request.args.get("verification_status")
        district_id_param = request.args.get("district_id")
        type_param = request.args.get("disaster_type")

        clauses = ["1=1"]
        params = []

        if severity_param and severity_param.strip():
            severity = SEVERITY_LEVELS.get(severity_param.strip().lower())
            if not severity:
                return jsonify({
                    "error": "Invalid severity_level. Allowed values: Critical, Severe, Moderate, Minor."
                }), 400
            clauses.append("i.severity_level = ?")
            params.append(severity)

        if status_param and status_param.strip():
            status = VERIFICATION_STATUSES.get(status_param.strip().lower())
            if not status:
                return jsonify({
                    "error": "Invalid verification_status. Allowed values: Unverified, Verified, Resolved."
                }), 400
            clauses.append("i.verification_status = ?")
            params.append(status)

        if district_id_param:
            try:
                clauses.append("i.district_id = ?")
                params.append(int(district_id_param))
            except ValueError:
                return jsonify({"error": "district_id must be an integer."}), 400

        if type_param and type_param.strip():
            clauses.append("i.disaster_type LIKE ?")
            params.append(f"%{type_param.strip()}%")

        where_sql = " AND ".join(clauses)
        query = f"""
            SELECT
                i.incident_id,
                i.district_id,
                d.district_name,
                d.state_id,
                s.state_name,
                i.reporter_name,
                i.reporter_phone,
                i.disaster_type,
                i.severity_level,
                i.estimated_affected_people,
                i.description,
                i.reported_at,
                i.verification_status
            FROM reported_incidents i
            LEFT JOIN districts d ON i.district_id = d.district_id
            LEFT JOIN states s ON d.state_id = s.state_id
            WHERE {where_sql}
            ORDER BY i.incident_id DESC;
        """

        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(query, params)
        incidents = [dict(row) for row in cursor.fetchall()]

        return jsonify({"incidents": incidents, "total": len(incidents)}), 200
    except Exception as e:
        return jsonify({"error": f"Failed to fetch incidents: {str(e)}"}), 500
    finally:
        if conn:
            conn.close()


if __name__ == "__main__":
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        get_engine_system()
    app.run(host="127.0.0.1", port=5000, debug=True)
