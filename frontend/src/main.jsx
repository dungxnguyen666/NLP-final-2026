import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./api";
import Workspace from "./Workspace";
import { Chat, History } from "./SupportingViews";
import "./styles.css";

const pages = {
  workspace: ["Soạn giáo án", "▤"],
  chat: ["Hỏi đáp theo bài", "◌"],
  history: ["Lịch sử giáo án", "◷"],
};
const defaultProfile = {
  duration_min: 45,
  class_size: 40,
  support_pct: 30,
  standard_pct: 50,
  extension_pct: 20,
  equipment: "Bảng và máy chiếu",
  learning_gap: "",
};
const connectionLabels = { loading: "Đang kết nối", ready: "Đã kết nối", error: "Mất kết nối" };

function currentPage() {
  const hash = window.location.hash.slice(1);
  return Object.hasOwn(pages, hash) ? hash : "workspace";
}

function Sidebar({ page }) {
  return (
    <aside className="sidebar">
      <a className="brand" href="#workspace" aria-label="Soạn Toán, trang soạn giáo án">
        <span className="brand-icon" aria-hidden="true">∑</span>
        <span>Soạn Toán<span className="brand-period">.</span><small>Không gian giáo viên</small></span>
      </a>
      <nav className="navigation" aria-label="Điều hướng chính">
        {Object.entries(pages).map(([id, [label, icon]]) => (
          <a className="nav-link" key={id} href={`#${id}`} aria-current={page === id ? "page" : undefined}>
            <span aria-hidden="true">{icon}</span>{label}
          </a>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <span className="book-mark" aria-hidden="true">10</span>
        <div><strong>Toán 10</strong><small>Kết nối tri thức</small></div>
      </div>
    </aside>
  );
}

function App() {
  const [page, setPage] = useState(currentPage);
  const [connection, setConnection] = useState("loading");
  const [loadError, setLoadError] = useState("");
  const [plan, setPlan] = useState(null);
  const [profile, setProfile] = useState(defaultProfile);
  const [tab, setTab] = useState("activities");

  useEffect(() => {
    function navigate() { setPage(currentPage()); }
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const versions = await api("/api/plans");
        const next = versions[0] || await api("/api/plans/sample");
        if (!active) return;
        setPlan(next);
        setProfile(next.profile);
        setConnection("ready");
      } catch (error) {
        if (!active) return;
        setLoadError(error.message);
        setConnection("error");
      }
    }
    load();
    return () => { active = false; };
  }, []);

  function openPlan(next) {
    setPlan(next);
    setProfile(next.profile);
    setTab("activities");
    window.location.hash = "workspace";
  }

  return (
    <>
      <a className="skip" href="#main" onClick={(event) => {
        event.preventDefault();
        document.getElementById("main").focus();
      }}>Đến nội dung</a>
      <div className="shell">
        <Sidebar page={page} />
        <main id="main" className="main" tabIndex={-1}>
          <header className="topbar">
            <div className="breadcrumb"><span>Không gian làm việc</span><span aria-hidden="true">/</span><strong>{pages[page][0]}</strong></div>
            <span className={`connection ${connection}`} aria-live="polite"><span />{connectionLabels[connection]}</span>
          </header>
          <Workspace visible={page === "workspace"} plan={plan} setPlan={setPlan} profile={profile} setProfile={setProfile}
            tab={tab} setTab={setTab} loading={connection === "loading"} loadError={loadError}
            onConnected={() => setConnection("ready")} />
          <Chat visible={page === "chat"} />
          {page === "history" && connection !== "loading" && <History onOpen={openPlan} />}
          <footer className="footer"><span>Soạn Toán</span><span>Bản demo · Bài 16</span></footer>
        </main>
      </div>
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
