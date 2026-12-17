import React, { useState, useEffect } from "react";
import {
  getDistricts,
  reportIncident,
  getIncidents,
} from "../services/api";
export default function ReportDisasterView() {
  const [districts, setDistricts] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);

  const [formData, setFormData] = useState({
    district_id: "",
    reporter_name: "",
    reporter_phone: "",
    disaster_type: "Flood",
    severity_level: "Severe",
    estimated_affected_people: "0",
    description: "",
  });

  const loadData = () => {
    setLoading(true);

    Promise.all([getDistricts(), getIncidents()])
      .then(([distData, incData]) => {
        setDistricts(distData.districts || []);
        setIncidents(incData.incidents || []);
        setLoading(false);
      })
      .catch((err) => {
        setError(err.message);
        setLoading(false);
      });
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleSubmit = (e) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);

    if (!formData.district_id) {
      setError("Please select the affected district.");
      return;
    }

    if (
      !formData.reporter_name.trim() ||
      formData.reporter_name.trim().length < 2
    ) {
      setError("Please enter a valid name.");
      return;
    }

    if (!formData.reporter_phone.trim()) {
      setError("Please enter a contact number.");
      return;
    }

    if (!formData.description.trim()) {
      setError("Please describe the incident.");
      return;
    }

    const affected = parseInt(
      formData.estimated_affected_people,
      10
    );

    if (isNaN(affected) || affected < 0) {
      setError("Enter a valid number of affected people.");
      return;
    }

    setSubmitting(true);

    reportIncident({
      district_id: parseInt(formData.district_id, 10),
      reporter_name: formData.reporter_name.trim(),
      reporter_phone: formData.reporter_phone.trim(),
      disaster_type: formData.disaster_type,
      severity_level: formData.severity_level,
      estimated_affected_people: affected,
      description: formData.description.trim(),
    })
      .then(() => {
        setSuccessMsg("Incident report submitted successfully.");

        setFormData({
          district_id: "",
          reporter_name: "",
          reporter_phone: "",
          disaster_type: "Flood",
          severity_level: "Severe",
          estimated_affected_people: "0",
          description: "",
        });

        loadData();
      })
      .catch((err) => {
        setError(err.message);
      })
      .finally(() => {
        setSubmitting(false);
      });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "20px" }}>
      <div className="panel">
        <div className="panel-heading">
          <div>
            <h2>Report a Disaster</h2>
            <p style={{ color: "#64748b", fontSize: "13px", marginTop: "4px" }}>
              Submit information about a disaster for review by the response team.
            </p>
          </div>
        </div>

        {successMsg && (
          <div className="alert-banner alert-success">
            <div>✓ {successMsg}</div>
          </div>
        )}

        {error && (
          <div className="alert-banner alert-error">
            <div>
              <strong>Error:</strong> {error}
            </div>
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ marginTop: "15px" }}>
          <div className="form-grid">
            <div className="form-group">
              <label className="form-label">
                Affected District & State *
              </label>
              <select
                className="form-control"
                value={formData.district_id}
                onChange={(e) =>
                  setFormData({ ...formData, district_id: e.target.value })
                }
                required
              >
                <option value="">Select District</option>
                {districts.map((d) => (
                  <option key={d.district_id} value={d.district_id}>
                    {d.district_name} ({d.state_name})
                  </option>
                ))}
              </select>
            </div>

            <div className="form-group">
              <label className="form-label">Disaster Type *</label>
              <select
                className="form-control"
                value={formData.disaster_type}
                onChange={(e) =>
                  setFormData({ ...formData, disaster_type: e.target.value })
                }
              >
                <option value="Flood">Riverine Flood</option>
                <option value="Heavy Rains">Heavy Rains</option>
                <option value="Inundation">Urban Waterlogging</option>
                <option value="Embankment Breach">Embankment / Dam Breach</option>
                <option value="Landslide">Landslide</option>
              </select>
            </div>

            <div className="form-group">
              <label className="form-label">Severity Level *</label>
              <select
                className="form-control"
                value={formData.severity_level}
                onChange={(e) =>
                  setFormData({ ...formData, severity_level: e.target.value })
                }
              >
                <option value="Critical">Critical</option>
                <option value="Severe">Severe</option>
                <option value="Moderate">Moderate</option>
                <option value="Minor">Minor</option>
              </select>
            </div>

            <div className="form-group">
              <label className="form-label">
                Estimated People Affected
              </label>
              <input
                type="number"
                min="0"
                className="form-control"
                placeholder="e.g. 50"
                value={formData.estimated_affected_people}
                onChange={(e) =>
                  setFormData({
                    ...formData,
                    estimated_affected_people: e.target.value,
                  })
                }
              />
            </div>

            <div className="form-group">
              <label className="form-label">Your Name *</label>
              <input
                type="text"
                className="form-control"
                placeholder="Full Name"
                value={formData.reporter_name}
                onChange={(e) =>
                  setFormData({ ...formData, reporter_name: e.target.value })
                }
                required
              />
            </div>

            <div className="form-group">
              <label className="form-label">Contact Number *</label>
              <input
                type="text"
                className="form-control"
                placeholder="Enter your phone number"
                value={formData.reporter_phone}
                onChange={(e) =>
                  setFormData({ ...formData, reporter_phone: e.target.value })
                }
                required
              />
            </div>

            <div className="form-group form-full">
              <label className="form-label">
                Incident Description *
              </label>
              <textarea
                className="form-control"
                placeholder="Describe the location, situation, damage, or assistance required..."
                value={formData.description}
                onChange={(e) =>
                  setFormData({ ...formData, description: e.target.value })
                }
                required
              />
            </div>
          </div>

          <div
            style={{
              marginTop: "18px",
              display: "flex",
              justifyContent: "flex-end",
            }}
          >
            <button
              type="submit"
              className="btn-submit"
              disabled={submitting}
            >
              {submitting ? "Submitting..." : "Submit Incident Report →"}
            </button>
          </div>
        </form>
      </div>

      <div className="panel">
        <div className="panel-heading">
          <div>
            <h2>Community Incident Reports</h2>
            <p style={{ color: "#64748b", fontSize: "13px", marginTop: "4px" }}>
              Recent reports submitted by citizens and volunteers.
            </p>
          </div>

          <span className="badge badge-unverified">
            Total Reports: {incidents.length}
          </span>
        </div>

        {loading ? (
          <div className="loading-state">
            <div className="spinner"></div>
            <p>Loading incident reports...</p>
          </div>
        ) : incidents.length === 0 ? (
          <div className="empty-state">
            <h3>No Incident Reports Found</h3>
            <p>
              Submitted reports will appear here.
            </p>
          </div>
        ) : (
          <div className="table-container">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Timestamp</th>
                  <th>Location</th>
                  <th>Disaster Type</th>
                  <th>Severity</th>
                  <th>Affected</th>
                  <th>Reporter</th>
                  <th>Details</th>
                  <th>Verification</th>
                </tr>
              </thead>

              <tbody>
                {incidents.map((inc) => (
                  <tr key={inc.incident_id}>
                    <td>
                      <small style={{ color: "#64748b" }}>
                        {inc.reported_at}
                      </small>
                    </td>

                    <td>
                      <strong>
                        {inc.district_name || `District #${inc.district_id}`}
                      </strong>
                      <div style={{ fontSize: "11px", color: "#64748b" }}>
                        {inc.state_name}
                      </div>
                    </td>

                    <td>{inc.disaster_type}</td>

                    <td>
                      <span
                        className={
                          inc.severity_level === "Critical"
                            ? "badge badge-crit"
                            : inc.severity_level === "Severe"
                            ? "badge badge-high"
                            : inc.severity_level === "Moderate"
                            ? "badge badge-mod"
                            : "badge badge-low"
                        }
                      >
                        {inc.severity_level}
                      </span>
                    </td>

                    <td>
                      {inc.estimated_affected_people || 0} people
                    </td>

                    <td>
                      <div>{inc.reporter_name}</div>
                      <small style={{ color: "#64748b" }}>
                        {inc.reporter_phone}
                      </small>
                    </td>

                    <td style={{ maxWidth: "250px" }}>
                      <span style={{ fontSize: "12px", color: "#334155" }}>
                        {inc.description}
                      </span>
                    </td>

                    <td>
                      <span className="badge badge-unverified">
                        {inc.verification_status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}




Save the file and test:
