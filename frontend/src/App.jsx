import { useState, useEffect } from "react";
import "./App.css";
import { getStats } from "./services/api";

import DashboardView from "./components/DashboardView";
import DisasterRecordsView from "./components/DisasterRecordsView";
import DisasterMapView from "./components/DisasterMapView";
import ResourcesView from "./components/ResourcesView";
import RequestResourcesView from "./components/RequestResourcesView";
import ReportDisasterView from "./components/ReportDisasterView";
import StatisticsView from "./components/StatisticsView";
const navigation = [
  ["⌂", "Dashboard"],
  ["📍", "Disaster Map"],
  ["▤", "Disaster Records"],
  ["▣", "Resources"],
  ["⚠", "Report Disaster"],
  ["♡", "Request Resources"],
  ["♧", "Volunteers"],
  ["▥", "Statistics"],
];

function App() {
  const [activePage, setActivePage] = useState("Dashboard");
  const [search, setSearch] = useState("");
  const [stats, setStats] = useState(null);
  const [statsLoading, setStatsLoading] = useState(true);
  const [statsError, setStatsError] = useState(null);

  const fetchDashboardStats = () => {
    setStatsLoading(true);
    setStatsError(null);

    getStats()
      .then((data) => {
        setStats(data);
        setStatsLoading(false);
      })
      .catch((err) => {
        setStatsError(err.message);
        setStatsLoading(false);
      });
  };

  useEffect(() => {
    fetchDashboardStats();
  }, []);

  const handleGlobalSearch = (e) => {
    e.preventDefault();

    if (search.trim()) {
      setActivePage("Disaster Records");
    }
  };

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-logo">+</div>
          <h2>
            Disaster
            <br />
            Resource Tracker
          </h2>
          <p>Be Prepared. Be Safe.</p>
        </div>

        <nav className="navigation">
          {navigation.map(([icon, name]) => (
            <button
              key={name}
              className={`nav-item ${activePage === name ? "active" : ""}`}
              onClick={() => setActivePage(name)}
            >
              <span className="nav-icon">{icon}</span>
              {name}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="india-symbol">India</div>
          <p>
            Together for a
            <br />
            Safer India
          </p>
        </div>
      </aside>

      <main className="main-content">
        <header className="topbar">
          <form onSubmit={handleGlobalSearch} className="search-box">
            <span>⌕</span>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search records, causes, states..."
            />
          </form>

          <div className="top-actions">
            <button
              className="notification"
              aria-label="Notifications"
              onClick={() => setActivePage("Request Resources")}
              title="Active Relief Requests"
            >
              {stats?.pending_requests_count ? (
                <span style={{ color: "#ef4444", fontWeight: "bold" }}>
                  ! {stats.pending_requests_count}
                </span>
              ) : (
                "♧"
              )}
            </button>

            <button className="profile">
              <span>Admin Officer</span>
            </button>
          </div>
        </header>

        <section className="hero">
          <div className="hero-content">
            <span className="hero-tag">
              INDIA EMERGENCY MANAGEMENT
            </span>
            <h1>Disaster Resource Tracker</h1>
            <h2>Real-Time Insights. Faster Relief.</h2>
            <p>
              Monitor disaster incidents, assess regional risks, and
              coordinate relief resources across India.
            </p>

            <button
              className="hero-button"
              onClick={() => setActivePage("Report Disaster")}
            >
              + Report a Disaster <span>→</span>
            </button>
          </div>
        </section>

        {activePage === "Dashboard" && (
          <DashboardView
            stats={stats}
            loading={statsLoading}
            error={statsError}
            onRetry={fetchDashboardStats}
            onNavigate={setActivePage}
          />
        )}

        {activePage === "Disaster Records" && (
          <DisasterRecordsView initialSearch={search} />
        )}

        {activePage === "Disaster Map" && (
          <DisasterMapView initialSearch={search} />
        )}

        {activePage === "Resources" && <ResourcesView />}

        {activePage === "Request Resources" && (
          <RequestResourcesView />
        )}

        {activePage === "Report Disaster" && (
          <ReportDisasterView />
        )}

        {activePage === "Statistics" && <StatisticsView />}

        {activePage === "Volunteers" && (
          <section className="panel" style={{ minHeight: "450px" }}>
            <div className="panel-heading">
              <div>
                <h2>Community Volunteers & Response Network</h2>
                <p
                  style={{
                    color: "#64748b",
                    fontSize: "13px",
                    marginTop: "4px",
                  }}
                >
                  Information about volunteers and emergency response teams.
                </p>
              </div>
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(250px, 1fr))",
                gap: "16px",
                marginTop: "20px",
              }}
            >
              <div className="volunteer-card">
                <h3>First Responders Network</h3>
                <p>
                  Local volunteers who assist with rescue operations,
                  evacuation, and emergency response.
                </p>
                <div className="volunteer-stat">
                  732 Districts Covered
                </div>
              </div>

              <div className="volunteer-card">
                <h3>Medical Relief Teams</h3>
                <p>
                  Medical volunteers who provide first aid, emergency
                  treatment, and support during disaster situations.
                </p>
                <div className="volunteer-stat">
                  8,000+ Registered First Aiders
                </div>
              </div>

              <div className="volunteer-card">
                <h3>Logistics & Supply Teams</h3>
                <p>
                  Teams responsible for transporting essential supplies
                  from storage centres to affected areas.
                </p>
                <div className="volunteer-stat">
                  24/7 Dispatch Readiness
                </div>
              </div>
            </div>

            <div
              style={{
                marginTop: "30px",
                background: "#eff6ff",
                padding: "20px",
                borderRadius: "10px",
                border: "1px solid #bfdbfe",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
              }}
            >
              <div>
                <h4 style={{ color: "#1e40af", fontSize: "15px" }}>
                  Join the Disaster Response Network
                </h4>
                <p
                  style={{
                    color: "#3b82f6",
                    fontSize: "13px",
                    marginTop: "4px",
                  }}
                >
                  Contact the response team to learn about volunteer
                  registration.
                </p>
              </div>

              <button
                className="btn-submit"
                onClick={() => setActivePage("Report Disaster")}
                style={{ fontSize: "13px" }}
              >
                Volunteer Signup →
              </button>
            </div>
          </section>
        )}

        <footer className="footer">
          Disaster Resource Tracker · India
          <span>
            Connecting 732 districts, 6,876 historical flood events,
            and relief resources.
          </span>
        </footer>
      </main>
    </div>
  );
}

export default App;
