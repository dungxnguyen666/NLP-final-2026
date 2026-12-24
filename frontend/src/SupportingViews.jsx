import { useEffect, useRef, useState } from "react";
import { api, exportUrl } from "./api";
import MathText from "./MathText";

const defaultQuestions = [
  ["Đỉnh parabol (B16)", "Tìm tọa độ đỉnh của parabol như thế nào?"],
  ["Quy tắc cộng/nhân (B23)", "Khi nào áp dụng quy tắc cộng và quy tắc nhân?"],
  ["Chỉnh hợp vs Tổ hợp (B24)", "Phân biệt chỉnh hợp và tổ hợp thế nào?"],
  ["Ngoài phạm vi", "Công thức tính đạo hàm của sin(x) là gì?"],
];

const statusLabels = {
  VERIFIED: "Qua kiểm định tự động",
  DRAFT: "Bản nháp",
  NEEDS_REVIEW: "Cần rà soát",
};

export function Chat({ visible, syllabus = [], defaultLessonId = "", onOpenSource }) {
  const [question, setQuestion] = useState("");
  const [scopeLessonId, setScopeLessonId] = useState("");
  const [messages, setMessages] = useState([]);
  const [asking, setAsking] = useState(false);
  const messagesRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    const log = messagesRef.current;
    if (visible && log) log.scrollTop = log.scrollHeight;
  }, [visible, messages]);

  const validHistoryCount = messages.filter((msg) => !msg.isError && (msg.text || msg.answer)).length;
  const activeScopeId = scopeLessonId || defaultLessonId || "";
  const activeLesson = syllabus.find((item) => item.lesson_id === activeScopeId) || null;
  const promptChips = activeLesson
    ? [
        [`Tóm tắt trọng tâm (${activeLesson.lesson_id})`, `Tóm tắt ngắn gọn định nghĩa và công thức trọng tâm của bài ${activeLesson.title}.`],
        [`Lỗi sai thường gặp`, `Học sinh thường mắc những lỗi sai nào khi học bài ${activeLesson.title}?`],
        [`Ví dụ mức Vận dụng (Bloom)`, `Cho 1 ví dụ ngắn mức Vận dụng (Thang đo Bloom) bám sát bài ${activeLesson.title}.`],
        [`Ngoài phạm vi`, "Công thức tính đạo hàm của sin(x) là gì?"],
      ]
    : defaultQuestions;

  function resetConversation() {
    if (asking) return;
    setMessages([]);
    setQuestion("");
    inputRef.current?.focus();
  }

  async function ask(text) {
    const value = text.trim();
    if (!value || asking) return;
    const recentHistory = messages
      .filter((msg) => !msg.isError && (msg.text || msg.answer))
      .slice(-6)
      .map((msg) => ({
        role: msg.role === "user" ? "user" : "assistant",
        content: String(msg.text || msg.answer).trim().slice(0, 1800),
      }))
      .filter((turn) => turn.content.length > 0);
    setQuestion("");
    setMessages((current) => [...current, { text: value, role: "user", scope: scopeLessonId }]);
    setAsking(true);
    try {
      const payload = {
        text: value,
        ...(scopeLessonId ? { lesson_id: scopeLessonId } : {}),
        ...(recentHistory.length > 0 ? { history: recentHistory } : {}),
      };
      const answer = await api("/api/qa", "POST", payload);
      setMessages((current) => [...current, { ...answer, role: "answer-message" }]);
    } catch (error) {
      setMessages((current) => [
        ...current.slice(0, -1),
        // Keep a rejected question out of the history, or the server would reject every later question too.
        { ...current.at(-1), isError: true },
        { text: error.message, role: "answer-message", abstained: true, isError: true },
      ]);
    } finally {
      setAsking(false);
      inputRef.current?.focus();
    }
  }

  return (
    <section id="chat" className="view secondary" aria-labelledby="chat-title" hidden={!visible}>
      <header className="sub-header">
        <h1 id="chat-title">Hỏi đáp theo SGK<span>.</span></h1>
        <p>Tra cứu có trích dẫn trang in từ 6 chương Toán 10 KNTT (hoặc khóa đúng phạm vi 1 bài đang dạy).</p>
      </header>
      <div className="card conversation">
        <div className="qa-scope-bar">
          <label htmlFor="qa-scope">Phạm vi tra cứu</label>
          <select id="qa-scope" value={scopeLessonId} onChange={(e) => setScopeLessonId(e.target.value)}>
            <option value="">Toàn bộ 6 chương hỗ trợ (16 bài + 6 ôn chương)</option>
            {syllabus.map((item) => (
              <option key={item.lesson_id} value={item.lesson_id}>
                Tập {item.volume} · Ch.{item.chapter} · {item.lesson_id.endsWith("_REV") ? item.title : `Bài ${item.lesson_order}: ${item.title}`}
              </option>
            ))}
          </select>
          {defaultLessonId && scopeLessonId !== defaultLessonId && (
            <button type="button" className="secondary-button" onClick={() => setScopeLessonId(defaultLessonId)}>
              Khóa theo bài đang soạn ({defaultLessonId})
            </button>
          )}
          {messages.length > 0 && (
            <>
              <span className="qa-context-badge" aria-live="polite">
                Ngữ cảnh: {Math.min(validHistoryCount, 6)} lượt
              </span>
              <button
                type="button"
                className="secondary-button"
                disabled={asking}
                onClick={resetConversation}
              >
                Hội thoại mới
              </button>
            </>
          )}
        </div>

        <div className="suggestions" aria-label="Câu hỏi gợi ý">
          {promptChips.map(([label, text]) => (
            <button key={label} type="button" disabled={asking} onClick={() => ask(text)}>{label}</button>
          ))}
        </div>

        <div className="messages" ref={messagesRef} role="log" aria-label="Tin nhắn">
          {messages.map((msg, index) => (
            <div key={index} className={`message ${msg.role}${msg.abstained ? " abstained" : ""}`}>
              {msg.abstained && (
                <span className="abstain-tag">{msg.isError ? "Chưa gửi được" : "Chưa đủ căn cứ trong phạm vi SGK"}</span>
              )}
              <div className="message-text"><MathText text={msg.text || msg.answer} /></div>
              {msg.citations?.length > 0 ? (
                <div className="citation-list">
                  {msg.citations.map((cit) => (
                    <button
                      key={cit.chunk_id}
                      type="button"
                      className="source-chip"
                      onClick={() => onOpenSource?.(cit.chunk_id)}
                      title={cit.quote}
                    >
                      {cit.chunk_id} · {cit.lesson_id}{cit.printed_page ? ` · Tr.${cit.printed_page}` : ""}
                    </button>
                  ))}
                </div>
              ) : (
                msg.source && <small>{msg.source}</small>
              )}
            </div>
          ))}
        </div>

        <form
          className="question-form"
          onSubmit={(event) => {
            event.preventDefault();
            ask(question);
          }}
        >
          <label className="sr-only" htmlFor="question">Câu hỏi</label>
          <input
            id="question"
            name="text"
            ref={inputRef}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="Nhập câu hỏi về nội dung SGK Toán 10…"
            maxLength={500}
            required
          />
          <button className="primary" type="submit" disabled={asking}>Gửi câu hỏi <span aria-hidden="true">→</span></button>
        </form>
      </div>
    </section>
  );
}

export function History({ onOpen }) {
  const [snapshots, setSnapshots] = useState(null);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState(null);
  const [notice, setNotice] = useState("");

  async function refresh() {
    try {
      const result = await api("/api/sessions/snapshots");
      setSnapshots(result);
      setError("");
    } catch (problem) {
      setError(problem.message);
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function handleRollback(planId) {
    setBusyId(planId);
    setNotice("");
    try {
      const restored = await api(`/api/plans/${planId}/rollback`, "POST");
      setNotice(`Đã khôi phục thành phiên bản mới v${restored.version} (bản cũ vẫn giữ nguyên).`);
      await refresh();
    } catch (problem) {
      setError(problem.message);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section id="history" className="view secondary" aria-labelledby="history-title">
      <header className="sub-header">
        <h1 id="history-title">Lịch sử giáo án<span>.</span></h1>
        <p>Quản lý mọi phiên bản đã lưu trong SQLite, xem phần đã sửa (diff), khôi phục (rollback) hoặc tải lại học liệu.</p>
      </header>
      <div className="card history-list" aria-live="polite">
        {notice && <p className="feedback">{notice}</p>}
        {error ? (
          <p className="feedback error">{error}</p>
        ) : snapshots === null ? (
          <p>Đang tải lịch sử…</p>
        ) : snapshots.length === 0 ? (
          <p>Bạn chưa lưu giáo án nào. Hãy tạo hoặc chỉnh sửa một giáo án trong mục Soạn giáo án.</p>
        ) : (
          snapshots.map((snap) => {
            const plan = snap.plan;
            const issueCount = (snap.hard_issues?.length || 0) + (snap.review?.issues?.length || 0);
            const mathTotal = snap.math_results?.length || 0;
            const mathPass = (snap.math_results || []).filter((item) => item.status === "PASS").length;
            return (
              <div className="history-row" key={plan.id}>
                <div className="history-info">
                  <div className="badge-row">
                    <strong><MathText text={plan.title} /></strong>
                    <span className="version">v{snap.version}</span>
                    <span className={`status-badge status-${(plan.review_status || "draft").toLowerCase()}`}>
                      {statusLabels[plan.review_status] || plan.review_status}
                    </span>
                    {snap.review && (
                      <span className="telemetry-chip">Critic: {Math.round(snap.review.quality_score)}/100</span>
                    )}
                    {mathTotal > 0 && (
                      <span className="telemetry-chip ok">SymPy: {mathPass}/{mathTotal} PASS</span>
                    )}
                    {issueCount > 0 && <span className="issue-pill">{issueCount} lỗi ghi nhận</span>}
                  </div>
                  <p>
                    {plan.lesson_id || "B16"} · {plan.profile.duration_min} phút · {plan.profile.class_size} học sinh
                    {snap.patched_activity_ids?.length > 0 && ` · Đã sửa: ${snap.patched_activity_ids.join(", ")}`}
                  </p>
                  {snap.diff_summary?.length > 0 && (
                    <ul className="diff-list">
                      {snap.diff_summary.map((line, i) => <li key={i}>{line}</li>)}
                    </ul>
                  )}
                </div>
                <div className="history-actions">
                  <button className="secondary-button" type="button" onClick={() => onOpen(plan)}>
                    Mở bản này
                  </button>
                  <button
                    className="secondary-button"
                    type="button"
                    disabled={busyId === plan.id}
                    onClick={() => handleRollback(plan.id)}
                  >
                    {busyId === plan.id ? "Đang khôi phục…" : "Rollback"}
                  </button>
                  <a className="download" href={exportUrl(plan.id, "docx", true)}>DOCX GV</a>
                  <a className="download" href={exportUrl(plan.id, "docx", false)}>Phiếu HS</a>
                  <a className="download" href={exportUrl(plan.id, "pdf", true)}>PDF GV</a>
                  <a className="download" href={exportUrl(plan.id, "pdf", false)}>PDF HS</a>
                </div>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}

export function SourceModal({ chunkId, onClose }) {
  const [chunk, setChunk] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setChunk(null);
    setError("");
    api(`/api/chunks/${encodeURIComponent(chunkId)}`)
      .then((data) => { if (active) setChunk(data); })
      .catch((err) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [chunkId]);

  useEffect(() => {
    function onKey(event) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={`Nguồn SGK ${chunkId}`} onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <header className="modal-header">
          <div>
            <span className="version">{chunkId}</span>
            <h3>Nguồn SGK Toán 10 KNTT</h3>
          </div>
          <button type="button" className="secondary-button" onClick={onClose}>Đóng ✕</button>
        </header>
        <div className="modal-body">
          {error ? (
            <p className="feedback error">{error}</p>
          ) : !chunk ? (
            <p>Đang tải đoạn nguồn SGK…</p>
          ) : (
            <>
              <div className="preview-meta">
                <span>Tập {chunk.volume}</span>
                <span>Chương {chunk.chapter}</span>
                <span>{chunk.lesson_id}</span>
                <span>Loại: {chunk.block_type}</span>
                {chunk.printed_page && <span>Trang in: {chunk.printed_page}</span>}
              </div>
              <div className="source-text-box"><MathText text={chunk.content_md} /></div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
