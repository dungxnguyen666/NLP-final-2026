import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api } from "./api";
import Workspace from "./Workspace";
import { Chat, History, SourceModal } from "./SupportingViews";
import "katex/dist/katex.min.css";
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
        <div><strong>Toán 10 · 2 Tập</strong><small>Kết nối tri thức (16 bài)</small></div>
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
        setSyllabus(Array.isArray(syllabusList) ? syllabusList : []);
        setPlan(next);
        setProfile(next.profile);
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
    setProfile(next.profile);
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
      <div className="shell">
        <Sidebar page={page} />
        <main id="main" className="main" tabIndex={-1}>
          <header className="topbar">
            <div className="breadcrumb"><span>Không gian làm việc</span><span aria-hidden="true">/</span><strong>{pages[page][0]}</strong></div>
            <span className={`connection ${connection}`} aria-live="polite"><span />{connectionLabels[connection]}</span>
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
            <span>Soạn Toán · Toán 10 KNTT</span>
            <span>16 bài chính &amp; 6 mục ôn chương · Lưu trữ SQLite</span>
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
