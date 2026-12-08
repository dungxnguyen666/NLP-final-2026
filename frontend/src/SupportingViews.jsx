import { useEffect, useRef, useState } from "react";
import { api } from "./api";

const questions = [
  ["Tìm tọa độ đỉnh", "Tìm tọa độ đỉnh của parabol thế nào?"],
  ["Xác định chiều mở", "Khi nào parabol mở lên?"],
];

export function Chat({ visible }) {
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState([]);
  const [asking, setAsking] = useState(false);
  const messagesRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    const log = messagesRef.current;
    if (visible) log.scrollTop = log.scrollHeight;
  }, [visible, messages]);

  async function ask(text) {
    const value = text.trim();
    if (!value || asking) return;
    setQuestion("");
    setMessages((current) => [...current, { text: value, role: "user" }]);
    setAsking(true);
    try {
      const answer = await api("/api/qa", "POST", { text: value });
      setMessages((current) => [...current, { ...answer, role: "answer-message" }]);
    } catch (error) {
      setMessages((current) => [...current, { text: error.message, role: "answer-message" }]);
    } finally {
      setAsking(false);
      inputRef.current?.focus();
    }
  }

  return (
    <section id="chat" className="view secondary" aria-labelledby="chat-title" hidden={!visible}>
      <header className="sub-header"><h1 id="chat-title">Hỏi đáp theo bài<span>.</span></h1><p>Tra cứu nội dung mẫu của Bài 16 · Hàm số bậc hai.</p></header>
      <div className="card conversation">
        <div className="suggestions" aria-label="Câu hỏi gợi ý">
          {questions.map(([label, text]) => <button key={label} type="button" disabled={asking} onClick={() => ask(text)}>{label}</button>)}
        </div>
        <div className="messages" ref={messagesRef} role="log" aria-label="Tin nhắn">
          {messages.map(({ text, role, source }, index) => (
            <div key={index} className={`message ${role}`}>{text}{source && <small>{source}</small>}</div>
          ))}
        </div>
        <form className="question-form" onSubmit={(event) => {
          event.preventDefault();
          ask(question);
        }}>
          <label className="sr-only" htmlFor="question">Câu hỏi</label>
          <input id="question" name="text" ref={inputRef} value={question} onChange={(event) => setQuestion(event.target.value)}
            placeholder="Nhập câu hỏi về hàm số bậc hai…" maxLength={500} required />
          <button className="primary" type="submit" disabled={asking}>Gửi câu hỏi <span aria-hidden="true">→</span></button>
        </form>
      </div>
    </section>
  );
}

export function History({ onOpen }) {
  const [plans, setPlans] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    api("/api/plans").then((result) => {
      if (current) setPlans(result);
    }).catch((problem) => {
      if (current) setError(problem.message);
    });
    return () => { current = false; };
  }, []);

  return (
    <section id="history" className="view secondary" aria-labelledby="history-title">
      <header className="sub-header"><h1 id="history-title">Lịch sử giáo án<span>.</span></h1><p>Xem lại các phiên bản đã tạo trong phiên demo.</p></header>
      <div className="card history-list" aria-live="polite">
        {error ? <p className="feedback error">{error}</p> : plans === null ? <p>Đang tải lịch sử…</p>
          : plans.length === 0 ? <p>Bạn chưa lưu giáo án nào. Tạo hoặc chỉnh một bản trong mục Soạn giáo án.</p>
          : plans.map((plan) => (
            <div className="history-row" key={plan.id}>
              <div><strong>{plan.title}</strong><p>Phiên bản {plan.version} · {plan.profile.duration_min} phút · {plan.profile.class_size} học sinh</p></div>
              <button className="secondary-button" type="button" onClick={() => onOpen(plan)}>Mở phiên bản</button>
            </div>
          ))}
      </div>
    </section>
  );
}
