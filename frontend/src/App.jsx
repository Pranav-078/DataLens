import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import {
  Activity, ArrowUpRight, BookOpen, ChevronDown, Database, FileUp,
  GitBranch, LayoutDashboard, LogOut, Moon, Sparkles, Sun, TriangleAlert
} from "lucide-react";
import { Dashboard } from "./pages/Dashboard";
import { UploadPage } from "./pages/UploadPage";
import { DatasetsPage } from "./pages/DatasetsPage";
import { IssuesPage } from "./pages/IssuesPage";
import { RelationshipsPage } from "./pages/RelationshipsPage";
import { LoginPage } from "./pages/LoginPage";
import { AiWorkspace } from "./pages/AiWorkspace";
import {
  checkApiReadiness, getProjectSummary, getProjectVersions, getAuthSession,
  loginUser, registerUser, logoutUser
} from "./services/api";

function Shell({ children, onLogout, apiStatus, theme, onToggleTheme, currentUser, projectName }) {
  const displayName = currentUser?.name || "Workspace user";
  const avatarText = displayName.split(/\\s+/).filter(Boolean).slice(0, 2).map(part => part[0]).join("").toUpperCase() || "DL";
  const links = [
    ["/", "Overview", LayoutDashboard],
    ["/datasets", "Data catalog", Database],
    ["/upload", "Upload CSVs", FileUp],
    ["/issues", "Quality issues", TriangleAlert],
    ["/relationships", "Relationships", GitBranch]
  ];

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark"><Activity size={19}/></div><span>data<span className="brand-accent">lens</span></span><small>BETA</small></div>
      <div className="workspace-switch"><b>{avatarText}</b><span><strong>{projectName || "DataLens workspace"}</strong><small>Personal workspace</small></span><ChevronDown size={14}/></div>
      <div className="nav-label">WORKSPACE</div>
      {links.map(([to, label, Icon]) => <NavLink end={to === "/"} to={to} key={to} className={({ isActive }) => "nav-link" + (isActive ? " active" : "")}><Icon size={17}/>{label}</NavLink>)}
      <div className="nav-label nav-gap">INTELLIGENCE</div>
      <NavLink to="/ai" className={({ isActive }) => "nav-link" + (isActive ? " active" : "")}><Sparkles size={17}/>AI workspace</NavLink>
      <div className="sidebar-bottom">
        <div className="help-card"><BookOpen size={16}/><strong>New to DataLens?</strong><p>Explore how data quality monitoring works.</p><a href="https://github.com/Pranav-078/DataLens" target="_blank" rel="noreferrer">View documentation <ArrowUpRight size={13}/></a></div>
        <button className="profile-row" onClick={onLogout} aria-label={"Sign out " + displayName}><b>{avatarText}</b><span><strong>{displayName}</strong><small>{currentUser?.email || "Preview workspace"}</small></span><LogOut size={15}/></button>
      </div>
    </aside>
    <main className="main-area">
      <header className="topbar">
        <div className="crumb">Workspace <i>/</i> <strong>{({ "/": "Overview", "/datasets": "Data catalog", "/upload": "Upload CSVs", "/issues": "Quality issues", "/relationships": "Relationships", "/ai": "AI workspace" })[location.pathname] || "Workspace"}</strong></div>
        <div className="top-actions"><span className={"api-status " + apiStatus}><i/> {apiStatus === "ready" ? "API connected" : apiStatus === "checking" ? "Checking API…" : "API unavailable"}</span><button type="button" className="theme-toggle" onClick={onToggleTheme} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`} aria-pressed={theme === "dark"} title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}>{theme === "dark" ? <Sun size={16}/> : <Moon size={16}/>}<span>{theme === "dark" ? "Light mode" : "Dark mode"}</span></button><b className="top-avatar" aria-label={displayName}>{avatarText}</b></div>
      </header>
      <div className="page-content">{children}</div>
    </main>
  </div>;
}

export default function App() {
  const [auth, setAuth] = useState(false);
  const [currentUser, setCurrentUser] = useState(null);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [registrationAllowed, setRegistrationAllowed] = useState(true);
  const [authChecking, setAuthChecking] = useState(true);
  const [authCheckError, setAuthCheckError] = useState("");
  const [apiStatus, setApiStatus] = useState("checking");
  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem("datalens-theme") === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  });
  const [projectId, setProjectId] = useState(() => localStorage.getItem("datalens-project-id") || "");
  const [versionId, setVersionId] = useState(() => localStorage.getItem("datalens-version-id") || "");
  const [projectName, setProjectName] = useState(() => localStorage.getItem("datalens-project-name") || "Your workspace");
  const navigate = useNavigate();

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("datalens-theme", theme);
    } catch {
      // Keep the in-memory theme usable when browser storage is unavailable.
    }
  }, [theme]);

  const toggleTheme = () => {
    setTheme(current => current === "dark" ? "light" : "dark");
  };

  useEffect(() => {
    let active = true;
    getAuthSession().then(response => {
      if (!active) return;
      setAuthEnabled(Boolean(response.data.authEnabled));
      setRegistrationAllowed(response.data.registrationAllowed !== false);
      setAuth(Boolean(response.data.authenticated));
      const restoredUser = response.data.user;
      setCurrentUser(restoredUser || null);
      if (restoredUser?.projectId) {
        setProjectId(restoredUser.projectId);
        localStorage.setItem("datalens-project-id", restoredUser.projectId);
      }
      if (restoredUser?.projectName) {
        setProjectName(restoredUser.projectName);
        localStorage.setItem("datalens-project-name", restoredUser.projectName);
      }
    }).catch(() => {
      if (!active) return;
      setAuthEnabled(true);
      setAuth(false);
      setAuthCheckError("Unable to reach the API. Check that the DataLens backend is running.");
    }).finally(() => {
      if (active) setAuthChecking(false);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!auth || !projectId) return undefined;
    let active = true;

    // Restore the newest successfully profiled version on app startup.
    // Older versions remain available from the Data Catalog version history.
    getProjectVersions(projectId).then(response => {
      if (!active) return;
      const versions = response.data.versions || [];
      const latestReady = versions.find(version => version.status === "ready") || versions[0];
      if (latestReady?.id) {
        setVersionId(latestReady.id);
        localStorage.setItem("datalens-version-id", latestReady.id);
      }
    }).catch(() => {
      // Keep the locally selected version available when version history cannot be reached.
    });

    return () => { active = false; };
  }, [auth, projectId]);

  useEffect(() => {
    if (!auth) return undefined;
    let active = true;
    checkApiReadiness().then(() => {
      if (active) setApiStatus("ready");
    }).catch(() => {
      if (active) setApiStatus("offline");
    });
    return () => { active = false; };
  }, [auth]);

  const logout = async () => {
    try {
      if (authEnabled) await logoutUser();
    } catch {
      // Clear the local session even if the logout request fails.
    } finally {
      setAuth(false);
      setCurrentUser(null);
      navigate("/login");
    }
  };

  const applyAuthenticatedUser = user => {
    setCurrentUser(user || null);
    if (user?.projectId) {
      setProjectId(user.projectId);
      localStorage.setItem("datalens-project-id", user.projectId);
    }
    if (user?.projectName) {
      setProjectName(user.projectName);
      localStorage.setItem("datalens-project-name", user.projectName);
    }
  };

  const handleLogin = async credentials => {
    const response = await loginUser(credentials);
    applyAuthenticatedUser(response.data.user);
    setAuth(true);
    setAuthCheckError("");
    navigate("/");
  };

  const handleRegister = async credentials => {
    const response = await registerUser(credentials);
    applyAuthenticatedUser(response.data.user);
    setAuth(true);
    setAuthCheckError("");
    navigate("/");
  };

  const continuePreview = () => {
    setCurrentUser(null);
    setAuth(true);
    navigate("/");
  };

  const selectVersion = nextVersionId => {
    setVersionId(nextVersionId);
    localStorage.setItem("datalens-version-id", nextVersionId);
  };

  const complete = async result => {
    setProjectId(result.projectId);
    selectVersion(result.versionId);
    localStorage.setItem("datalens-project-id", result.projectId);
    try {
      const response = await getProjectSummary(result.projectId);
      const name = response.data.name || "DataLens project";
      setProjectName(name);
      localStorage.setItem("datalens-project-name", name);
    } catch {
      setProjectName("DataLens project");
    }
    navigate("/datasets");
  };

  if (authChecking) return <div className="auth-loading">Checking DataLens access…</div>;
  if (!auth) return <Routes><Route path="/login" element={<LoginPage authEnabled={authEnabled} registrationAllowed={registrationAllowed} onLogin={handleLogin} onRegister={handleRegister} onContinue={continuePreview} initialNotice={authCheckError}/>}/><Route path="*" element={<Navigate to="/login" replace/>}/></Routes>;

  return <Shell onLogout={logout} apiStatus={apiStatus} theme={theme} onToggleTheme={toggleTheme} currentUser={currentUser} projectName={projectName}>
    <Routes>
      <Route path="/" element={<Dashboard projectId={projectId} versionId={versionId}/>}/>
      <Route path="/upload" element={<UploadPage projectId={projectId} onComplete={complete}/>}/>
      <Route path="/datasets" element={<DatasetsPage projectId={projectId} versionId={versionId} projectName={projectName} onVersionChange={selectVersion}/>}/>
      <Route path="/issues" element={<IssuesPage projectId={projectId} versionId={versionId}/>}/>
      <Route path="/relationships" element={<RelationshipsPage projectId={projectId} versionId={versionId}/>}/>
      <Route path="/ai" element={<AiWorkspace projectId={projectId} versionId={versionId}/>}/>
      <Route path="*" element={<Navigate to="/" replace/>}/>
    </Routes>
  </Shell>;
}
