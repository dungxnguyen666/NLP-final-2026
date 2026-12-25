import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { dropOtherLessonsGaps } from "./gaps";
import { api } from "./api";
import Workspace from "./Workspace";
import { Chat, History, SourceModal } from "./SupportingViews";
import "katex/dist/katex.min.css";
import "./styles.css";

const pages = {
  workspace: ["Soạn giáo án", "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6"],
  chat: ["Hỏi đáp theo bài", "M4 5h16v11H11l-4 4v-4H4zM8 9h8M8 12h5"],
  history: ["Lịch sử giáo án", "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2"],
};
const NAV_COLLAPSED_KEY = "soan-toan-nav-collapsed";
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

function readNavCollapsed() {
  try {
    return window.localStorage.getItem(NAV_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function Icon({ path }) {
  return <svg className="icon" viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>;
}

function Sidebar({ page, collapsed, onToggle }) {
  const toggleLabel = collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên";
  return (
    <aside className="sidebar">
      <button type="button" className="nav-toggle" aria-expanded={!collapsed} aria-label={toggleLabel} title={toggleLabel} onClick={onToggle}>
        <Icon path="M4 6h16M4 12h16M4 18h16" />
      </button>
      <a className="brand" href="#workspace" aria-label="Soạn Toán, trang soạn giáo án">
        <span className="brand-icon" aria-hidden="true">∑</span>
        <span className="nav-text">Soạn Toán<span className="brand-period">.</span><small>Không gian giáo viên</small></span>
      </a>
      <nav className="navigation" aria-label="Điều hướng chính">
        {Object.entries(pages).map(([id, [label, icon]]) => (
          <a className="nav-link" key={id} href={`#${id}`} title={collapsed ? label : undefined} aria-current={page === id ? "page" : undefined}>
            <Icon path={icon} /><span className="nav-text">{label}</span>
          </a>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <span className="book-mark" aria-hidden="true">10</span>
        <div className="nav-text"><strong>Toán 10 · 2 Tập</strong><small>Kết nối tri thức (16 bài)</small></div>
      </div>
    </aside>
  );
}

function App() {
  const [page, setPage] = useState(currentPage);
  const [connection, setConnection] = useState("loading");
  const [loadError, setLoadError] = useState("");
  const [syllabus, setSyllabus] = useState([]);
  const [selectedLessonId, setSelectedLessonId] = useState("B16");
  const [plan, setPlan] = useState(null);
  const [profile, setProfile] = useState(defaultProfile);
  const [tab, setTab] = useState("activities");
  const [activeChunkId, setActiveChunkId] = useState(null);
  const [navCollapsed, setNavCollapsed] = useState(readNavCollapsed);

  function toggleNav() {
    const next = !navCollapsed;
    setNavCollapsed(next);
    try {
      window.localStorage.setItem(NAV_COLLAPSED_KEY, next ? "1" : "0");
    } catch {
      // The choice is only kept for this visit.
    }
  }

  useEffect(() => {
    function navigate() { setPage(currentPage()); }
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const [syllabusList, versions] = await Promise.all([
          api("/api/syllabus").catch(() => []),
          api("/api/plans"),
        ]);
        const next = versions[0] || await api("/api/plans/sample");
        if (!active) return;
        const lessons = Array.isArray(syllabusList) ? syllabusList : [];
        setSyllabus(lessons);
        setPlan(next);
        setProfile(dropOtherLessonsGaps(next.profile, lessons, next.lesson_id));
        if (next.lesson_id) setSelectedLessonId(next.lesson_id);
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
    setProfile(dropOtherLessonsGaps(next.profile, syllabus, next.lesson_id));
    if (next.lesson_id) setSelectedLessonId(next.lesson_id);
    setTab("activities");
    window.location.hash = "workspace";
  }

  return (
    <>
      <a className="skip" href="#main" onClick={(event) => {
        event.preventDefault();
        document.getElementById("main").focus();
      }}>Đến nội dung</a>
      <div className={`shell${navCollapsed ? " nav-collapsed" : ""}`}>
        <Sidebar page={page} collapsed={navCollapsed} onToggle={toggleNav} />
        <main id="main" className="main" tabIndex={-1}>
          <header className="topbar">
            <strong className="topbar-title">{page === "workspace" ? pages[page][0] : ""}</strong>
            <span className={`connection ${connection}`} aria-live="polite" hidden={connection === "ready"}><span />{connectionLabels[connection]}</span>
          </header>
          <Workspace
            visible={page === "workspace"}
            syllabus={syllabus}
            selectedLessonId={selectedLessonId}
            setSelectedLessonId={setSelectedLessonId}
            plan={plan}
            setPlan={setPlan}
            profile={profile}
            setProfile={setProfile}
            tab={tab}
            setTab={setTab}
            loading={connection === "loading"}
            loadError={loadError}
            onConnected={() => setConnection("ready")}
            onOpenSource={setActiveChunkId}
          />
          <Chat
            visible={page === "chat"}
            syllabus={syllabus}
            defaultLessonId={selectedLessonId}
            onOpenSource={setActiveChunkId}
          />
          {page === "history" && connection !== "loading" && (
            <History onOpen={openPlan} onOpenSource={setActiveChunkId} />
          )}
          <footer className="footer">
            <span>Soạn Toán · Toán 10 Kết nối tri thức với cuộc sống</span>
          </footer>
        </main>
      </div>
      {activeChunkId && (
        <SourceModal chunkId={activeChunkId} onClose={() => setActiveChunkId(null)} />
      )}
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
