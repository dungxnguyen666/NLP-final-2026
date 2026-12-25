import { useEffect, useRef, useState } from "react";
import { api, exportUrl } from "./api";
import { lessonLabel, sourceLabel } from "./labels";
import MathText from "./MathText";

const OUTSIDE_QUESTION = ["Thử câu ngoài SGK (sẽ từ chối)", "Công thức tính đạo hàm của sin(x) là gì?"];
// Set by backend/qa.py in front of what the textbook does not say itself.
const TEACHER_NOTE_HEADING = "Gợi ý của AI (nên xem lại):";
const defaultQuestions = [
  ["Đỉnh parabol (B16)", "Tìm tọa độ đỉnh của parabol như thế nào?"],
  ["Quy tắc cộng/nhân (B23)", "Khi nào áp dụng quy tắc cộng và quy tắc nhân?"],
  ["Chỉnh hợp vs Tổ hợp (B24)", "Phân biệt chỉnh hợp và tổ hợp thế nào?"],
  OUTSIDE_QUESTION,
];

const statusLabels = {
  VERIFIED: "Qua kiểm định tự động",
  DRAFT: "Bản nháp",
  NEEDS_REVIEW: "Cần rà soát",
};

function AnswerText({ text }) {
  const [fromTextbook, note] = String(text).split(TEACHER_NOTE_HEADING);
  return (
    <>
      <div className="message-text"><MathText text={fromTextbook.trim()} /></div>
      {note && (
        <div className="message-note">
          <strong>AI gợi ý thêm. Bạn xem lại trước khi dùng.</strong>
          <div className="message-text"><MathText text={note.trim()} /></div>
        </div>
      )}
    </>
  );
}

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
  }, [visible, messages, asking]);

  const activeScopeId = scopeLessonId || defaultLessonId || "";
  const activeLesson = syllabus.find((item) => item.lesson_id === activeScopeId) || null;
  const promptChips = activeLesson
    ? [
        ["Tóm tắt trọng tâm", `Tóm tắt ngắn gọn định nghĩa và công thức trọng tâm của bài ${activeLesson.title}.`],
        ["Lỗi sai thường gặp", `Học sinh thường mắc những lỗi sai nào khi học bài ${activeLesson.title}?`],
        ["Ví dụ mức Vận dụng", `Cho 1 ví dụ ngắn mức Vận dụng (Thang đo Bloom) bám sát bài ${activeLesson.title}.`],
        ["3 câu trắc nghiệm", `Cho 3 câu trắc nghiệm kèm đáp án để kiểm tra nhanh bài ${activeLesson.title}.`],
        OUTSIDE_QUESTION,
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
        <p>Dành cho giáo viên khi soạn bài. AI trả lời theo SGK Toán 10 và ghi rõ trang, câu ngoài SGK sẽ bị từ chối.</p>
      </header>
      <div className="card conversation">
        <div className="qa-scope-bar">
          <label htmlFor="qa-scope">Hỏi về</label>
          <select id="qa-scope" value={scopeLessonId} onChange={(e) => setScopeLessonId(e.target.value)}>
            <option value="">Tất cả các bài</option>
            {syllabus.map((item) => (
              <option key={item.lesson_id} value={item.lesson_id}>
                Tập {item.volume} · Ch.{item.chapter} · {item.lesson_id.endsWith("_REV") ? item.title : `Bài ${item.lesson_order}: ${item.title}`}
              </option>
            ))}
          </select>
          {defaultLessonId && scopeLessonId !== defaultLessonId && (
            <button type="button" className="secondary-button" onClick={() => setScopeLessonId(defaultLessonId)}>
              Chỉ hỏi về bài đang soạn
            </button>
          )}
          {messages.length > 0 && (
            <button type="button" className="secondary-button" disabled={asking} onClick={resetConversation}>
              Hội thoại mới
            </button>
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
                <span className="abstain-tag">{msg.isError ? "Chưa gửi được" : "Chưa trả lời được"}</span>
              )}
              {msg.found_elsewhere && <p className="message-hint">Bài đang chọn không có nội dung này, nên AI tìm trong các bài khác.</p>}
              <AnswerText text={msg.text || msg.answer} />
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
                      {sourceLabel(cit.chunk_id)} · {lessonLabel(cit.lesson_id)}{cit.printed_page ? ` · trang ${cit.printed_page}` : ""}
                    </button>
                  ))}
                </div>
              ) : (
                msg.source && <small>{msg.source}</small>
              )}
            </div>
          ))}
          {asking && <div className="message answer-message" role="status">Đang tìm trong SGK và soạn câu trả lời… Nếu hỏi nhiều câu liền nhau, có thể phải chờ khoảng 1 phút.</div>}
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
      setNotice(`Đã khôi phục thành phiên bản ${restored.version} (bản cũ vẫn giữ nguyên).`);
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
        <p>Mỗi lần tạo hoặc sửa được lưu thành một phiên bản. Bạn có thể mở lại, khôi phục hoặc tải về.</p>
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
          snapshots.map((snap, index) => {
            const plan = snap.plan;
            const issueCount = (snap.hard_issues?.length || 0) + (snap.review?.issues?.length || 0);
            return (
              <div className="history-row" key={plan.id}>
                <div className="history-info">
                  <div className="badge-row">
                    <strong><MathText text={plan.title} /></strong>
                    <span className="version">Phiên bản {snap.version}</span>
                    <span className={`status-badge status-${(plan.review_status || "draft").toLowerCase()}`}>
                      {statusLabels[plan.review_status] || plan.review_status}
                    </span>
                    {issueCount > 0 && <span className="issue-pill">{issueCount} chỗ cần xem</span>}
                  </div>
                  <p>
                    {plan.profile.duration_min} phút · {plan.profile.class_size} học sinh
                  </p>
                  {snap.diff_summary?.length > 0 && (
                    <ul className="diff-list">
                      {snap.diff_summary.map((line, i) => <li key={i}>{line}</li>)}
                    </ul>
                  )}
                </div>
                <div className="history-actions">
                  <button className="secondary-button" type="button" onClick={() => onOpen(plan)}>
                    Mở
                  </button>
                  {index > 0 && (
                    <button
                      className="secondary-button"
                      type="button"
                      disabled={busyId === plan.id}
                      onClick={() => handleRollback(plan.id)}
                    >
                      {busyId === plan.id ? "Đang khôi phục…" : "Khôi phục"}
                    </button>
                  )}
                  <a className="download" href={exportUrl(plan.id, "docx", true)}>Giáo án (Word)</a>
                  <a className="download" href={exportUrl(plan.id, "docx", false)}>Phiếu HS (Word)</a>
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
            <h3>SGK Toán 10 · {sourceLabel(chunkId)}</h3>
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
                <span>{lessonLabel(chunk.lesson_id)}</span>
                {chunk.printed_page && <span>Trang {chunk.printed_page}</span>}
              </div>
              <div className="source-text-box"><MathText text={chunk.content_md} /></div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
