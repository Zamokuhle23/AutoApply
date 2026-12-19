import { NavLink, Route, Routes } from "react-router-dom";
import Dashboard from "./pages/Dashboard";
import Discovery from "./pages/Discovery";
import Startups from "./pages/Startups";
import OutreachPage from "./pages/Outreach";
import FounderOpportunities from "./pages/FounderOpportunities";
import FounderEmails from "./pages/FounderEmails";
import FounderCampaign from "./pages/FounderCampaign";
import Autonomy from "./pages/Autonomy";
import Jobs from "./pages/Jobs";
import JobDetail from "./pages/JobDetail";
import Profile from "./pages/Profile";
import Documents from "./pages/Documents";
import Applications from "./pages/Applications";
import Providers from "./pages/Providers";
import Logs from "./pages/Logs";

const NAV = [
  ["/", "Dashboard"],
  ["/jobs", "Jobs"],
  ["/discovery", "Discovery"],
  ["/startups", "Startups"],
  ["/outreach", "Outreach"],
  ["/founder-opportunities", "Founder opportunities"],
  ["/founder-emails", "Founder emails"],
  ["/founder-campaign", "Founder campaign"],
  ["/autonomy", "Autonomy"],
  ["/profile", "Profile"],
  ["/documents", "Documents"],
  ["/applications", "Applications"],
  ["/providers", "AI providers"],
  ["/logs", "System & logs"],
] as const;

export default function App() {
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">A</span>
          <span>
            AutoApply
            <small>local-first job assistant</small>
          </span>
        </div>
        <nav>
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}>
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <p>Data stays on this machine.</p>
          <p>Nothing is submitted without your explicit confirmation.</p>
        </div>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/jobs" element={<Jobs />} />
          <Route path="/jobs/:id" element={<JobDetail />} />
          <Route path="/discovery" element={<Discovery />} />
          <Route path="/startups" element={<Startups />} />
          <Route path="/outreach" element={<OutreachPage />} />
          <Route path="/founder-opportunities" element={<FounderOpportunities />} />
          <Route path="/founder-emails" element={<FounderEmails />} />
          <Route path="/founder-campaign" element={<FounderCampaign />} />
          <Route path="/autonomy" element={<Autonomy />} />
          <Route path="/profile" element={<Profile />} />
          <Route path="/documents" element={<Documents />} />
          <Route path="/applications" element={<Applications />} />
          <Route path="/providers" element={<Providers />} />
          <Route path="/logs" element={<Logs />} />
        </Routes>
      </main>
    </div>
  );
}
