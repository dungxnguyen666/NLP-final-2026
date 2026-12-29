import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { sourceLabel } from "./labels";
import MathText from "./MathText";

const DOTS = "................................................................................................................";

const PHASE_TITLES = [
  ["khởi động", "Mở đầu (Khởi động)"],
  ["hình thành kiến thức", "Hình thành kiến thức mới"],
  ["luyện tập", "Luyện tập"],
  ["vận dụng", "Vận dụng"],
];

function lowerFirst(text) {
  return /^\p{Lu}\p{Ll}/u.test(text) ? text[0].toLowerCase() + text.slice(1) : text;
}

function hasMathSyntax(text) {
  if (!text) return false;
  return (
    /\$[^$\n]+\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]|\\[A-Za-z]{2,}/.test(text) ||
    /\b(?:d|t)?frac\s*\{|\bsqrt\s*[\[{(\s]|\^[0-9{nk+-]|\b[CAP]_[0-9n{]\^|\b[A-Za-z]_(?:0|1|2|3|n|k|min|max|bar|\{)/.test(text)
  );
}

export function LiveMathPreview({ text }) {
  if (!hasMathSyntax(text)) return null;
  return (
    <div className="math-live-preview" aria-live="polite">
      <span className="math-live-label">Xem công thức:</span>
      <span className="math-live-body">
        <MathText text={text} />
      </span>
    </div>
  );
}

export function phaseDisplayTitle(phase) {
  const lower = String(phase || "").toLowerCase();
  const match = PHASE_TITLES.find(([key]) => lower.includes(key));
  return match ? match[1] : phase || "Hoạt động";
}

function decapitalize(text) {
  return /^\p{Lu}(?!\p{Lu})/u.test(text) ? text[0].toLowerCase() + text.slice(1) : text;
}

// Same rule as the exported file: name the objectives of the activity, or fall back to its description.
function activityGoal(activity, plan, lesson) {
  const texts = {};
  for (const objective of lesson?.objectives || []) texts[objective.id] = objective.text;
  (plan.objectives || []).forEach((text, idx) => {
    texts[`${plan.lesson_id}_CUSTOM_${idx + 1}`] = text;
    texts[`${plan.lesson_id}_OBJ_${idx + 1}`] = text;
  });
  const goals = (activity.objective_ids || []).map((id) => texts[id]).filter(Boolean);
  if (goals.length === 0) return activity.description || activity.title;
  return `HS ${goals.map((goal) => decapitalize(goal.trim().replace(/[.;]+$/, ""))).join("; ")}.`;
}

// Tells the teacher, at the place itself, what the check found there.
function CheckNote({ spot, onEdit, isEditing = false }) {
  if (!spot) return null;
  return (
    <aside className={`check-note ${spot.level}`}>
      <strong>{spot.level === "fix" ? "Cần sửa" : "Nên xem lại"}</strong>
      {spot.reasons.map((reason) => <p key={reason}><MathText text={reason} /></p>)}
      {spot.answer && (
        <dl>
          <dt>Đáp án đang ghi</dt>
          <dd><MathText text={spot.answer} /></dd>
          {spot.aiResult && (
            <>
              <dt>AI giải ra</dt>
              <dd><MathText text={spot.aiResult} /></dd>
            </>
          )}
        </dl>
      )}
      {spot.aiResult && <p>AI cũng có thể nhầm. Bạn xem bên nào đúng rồi hãy sửa.</p>}
      {!isEditing && (
        <div className="check-note-actions">
          {onEdit && <button type="button" onClick={onEdit}>✎ Sửa</button>}
          {spot.canAskAi && <button type="button" onClick={spot.onAskAi}>{spot.recheckOnly ? "✧ Nhờ AI kiểm tra" : "✧ Nhờ AI sửa"}</button>}
          <button type="button" className="quiet" onClick={spot.onIgnore}>Không cần sửa</button>
        </div>
      )}
    </aside>
  );
}

function InlineEditFrame({
  anchor,
  spot,
  editKey,
  activeKey,
  canEdit,
  onStartEdit,
  editLabel = "Sửa",
  onAskAi,
  children,
  editor,
  className = "",
}) {
  const isEditing = canEdit && activeKey === editKey;
  if (isEditing) {
    return (
      <div className={`docx-inline-editing ${className}`} data-check-anchor={anchor}>
        <CheckNote spot={spot} isEditing />
        {editor}
      </div>
    );
  }
  return (
    <div
      className={`docx-editable ${canEdit ? "can-edit" : ""} ${className}`}
      data-check-anchor={anchor}
      onDoubleClick={canEdit ? () => onStartEdit(editKey) : undefined}
      title={canEdit ? "Nhấn nút Sửa hoặc nháy đúp để chỉnh sửa trực tiếp" : undefined}
    >
      <CheckNote spot={spot} onEdit={() => onStartEdit(editKey)} />
      {canEdit && !spot && (
        <div className="docx-edit-tools">
          <button
            type="button"
            className="docx-edit-btn"
            onClick={(event) => {
              event.stopPropagation();
              onStartEdit(editKey);
            }}
          >
            ✎ {editLabel}
          </button>
          {onAskAi && <button type="button" className="docx-edit-btn" onClick={onAskAi}>✧ Nhờ AI</button>}
        </div>
      )}
      {children}
    </div>
  );
}

function EditorActions({ saving, error, onCancel }) {
  return (
    <div className="docx-editor-footer">
      <div className="docx-editor-buttons">
        <button type="submit" className="primary" disabled={saving}>
          {saving ? "Đang lưu…" : "Lưu thay đổi"}
        </button>
        <button type="button" className="secondary-button" onClick={onCancel} disabled={saving}>
          Hủy
        </button>
      </div>
      {error && <p className="feedback error">{error}</p>}
    </div>
  );
}

function TitleEditor({ plan, onSave, onCancel }) {
  const [title, setTitle] = useState(plan.title || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    const clean = title.trim();
    if (!clean) {
      setError("Tiêu đề bài học không được để trống.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const updated = await api(`/api/plans/${plan.id}`, "PATCH", { title: clean });
      onSave(updated, "Đã cập nhật tên bài học.");
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="docx-inline-editor" onSubmit={submit}>
      <label>Tên bài học</label>
      <input value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
      <LiveMathPreview text={title} />
      <EditorActions saving={saving} error={error} onCancel={onCancel} />
    </form>
  );
}

function ObjectivesEditor({ plan, onSave, onCancel }) {
  const [objText, setObjText] = useState((plan.objectives || []).join("\n"));
  const [sharedCore, setSharedCore] = useState(plan.shared_core_task || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    const objectives = objText
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    if (objectives.length === 0) {
      setError("Cần ít nhất một mục tiêu bài học.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const updated = await api(`/api/plans/${plan.id}`, "PATCH", {
        objectives,
        shared_core_task: sharedCore.trim(),
      });
      onSave(updated, "Đã cập nhật mục I — Mục tiêu bài học.");
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="docx-inline-editor" onSubmit={submit}>
      <label>1. Về kiến thức <small>Mỗi dòng là một mục tiêu</small></label>
      <textarea rows={4} value={objText} onChange={(e) => setObjText(e.target.value)} autoFocus />
      <LiveMathPreview text={objText} />
      <label className="spaced-label">Nhiệm vụ trọng tâm chung (Shared Core)</label>
      <textarea rows={2} value={sharedCore} onChange={(e) => setSharedCore(e.target.value)} />
      <LiveMathPreview text={sharedCore} />
      <EditorActions saving={saving} error={error} onCancel={onCancel} />
    </form>
  );
}

function ActivityEditor({ plan, activity, onSave, onCancel }) {
  const [title, setTitle] = useState(activity.title || "");
  const [minutes, setMinutes] = useState(activity.minutes);
  const [description, setDescription] = useState(activity.description || "");
  const [teacherAction, setTeacherAction] = useState(activity.teacher_action || "");
  const [studentAction, setStudentAction] = useState(activity.student_action || "");
  const [expectedProduct, setExpectedProduct] = useState(activity.expected_product || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (!description.trim()) {
      setError("Nội dung hoạt động không được để trống.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const updated = await api(`/api/plans/${plan.id}/activities/${activity.id}`, "PATCH", {
        title: title.trim() || activity.title,
        minutes: Number(minutes),
        description: description.trim(),
        teacher_action: teacherAction.trim(),
        student_action: studentAction.trim(),
        expected_product: expectedProduct.trim(),
      });
      onSave(updated, `Đã lưu thay đổi cho hoạt động "${title.trim() || activity.title}".`);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="docx-inline-editor" onSubmit={submit}>
      <div className="two-fields compact-top">
        <div>
          <label>Tên hoạt động</label>
          <input value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
        </div>
        <div>
          <label>Thời lượng (phút)</label>
          <input type="number" min={1} max={120} value={minutes} onChange={(e) => setMinutes(e.target.value)} required />
        </div>
      </div>
      <label>b) Nội dung</label>
      <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      <LiveMathPreview text={description} />
      <label className="spaced-label">c) Sản phẩm dự kiến</label>
      <textarea rows={2} value={expectedProduct} onChange={(e) => setExpectedProduct(e.target.value)} />
      <LiveMathPreview text={expectedProduct} />
      <label className="spaced-label">d) Hoạt động của Giáo viên (Chuyển giao &amp; Kết luận)</label>
      <textarea rows={2} value={teacherAction} onChange={(e) => setTeacherAction(e.target.value)} />
      <LiveMathPreview text={teacherAction} />
      <label className="spaced-label">Hoạt động của Học sinh (Thực hiện &amp; Báo cáo)</label>
      <textarea rows={2} value={studentAction} onChange={(e) => setStudentAction(e.target.value)} />
      <LiveMathPreview text={studentAction} />
      <EditorActions saving={saving} error={error} onCancel={onCancel} />
    </form>
  );
}

function TierEditor({ plan, activity, tierIndex, task, tierLabel, onSave, onCancel }) {
  const [taskText, setTaskText] = useState(task.task || "");
  const [hintsText, setHintsText] = useState((task.hints || []).join("\n"));
  const [expectedProduct, setExpectedProduct] = useState(task.expected_product || "");
  const [answer, setAnswer] = useState(task.answer || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (!taskText.trim()) {
      setError("Đề bài không được để trống.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const updatedTiers = (activity.tiers || []).map((item, idx) =>
        idx === tierIndex
          ? {
              ...item,
              task: taskText.trim(),
              hints: hintsText
                .split("\n")
                .map((line) => line.trim())
                .filter(Boolean),
              expected_product: expectedProduct.trim(),
              answer: answer.trim(),
            }
          : item,
      );
      const updated = await api(`/api/plans/${plan.id}/activities/${activity.id}`, "PATCH", {
        tiers: updatedTiers,
      });
      onSave(updated, `Đã lưu chỉnh sửa cho ${tierLabel}.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="docx-inline-editor" onSubmit={submit}>
      <strong>Chỉnh sửa {tierLabel}</strong>
      <label className="spaced-label">Đề bài (học sinh nhìn thấy)</label>
      <textarea rows={4} value={taskText} onChange={(e) => setTaskText(e.target.value)} autoFocus />
      <LiveMathPreview text={taskText} />
      <label className="spaced-label">Gợi ý <small>Mỗi dòng 1 gợi ý</small></label>
      <textarea rows={2} value={hintsText} onChange={(e) => setHintsText(e.target.value)} />
      <LiveMathPreview text={hintsText} />
      <label className="spaced-label">Sản phẩm dự kiến</label>
      <textarea rows={2} value={expectedProduct} onChange={(e) => setExpectedProduct(e.target.value)} />
      <LiveMathPreview text={expectedProduct} />
      <label className="spaced-label">Đáp án chi tiết (chỉ hiện ở Bản Giáo viên)</label>
      <textarea rows={3} value={answer} onChange={(e) => setAnswer(e.target.value)} />
      <LiveMathPreview text={answer} />
      <EditorActions saving={saving} error={error} onCancel={onCancel} />
    </form>
  );
}

function ExitTicketEditor({ plan, index, item, onSave, onCancel }) {
  const [question, setQuestion] = useState(item.question || "");
  const [optionsText, setOptionsText] = useState((item.options || []).join("\n"));
  const [answer, setAnswer] = useState(item.answer || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (!question.trim()) {
      setError("Câu hỏi không được để trống.");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const updatedList = (plan.exit_ticket || []).map((entry, idx) =>
        idx === index
          ? {
              ...entry,
              question: question.trim(),
              options: optionsText
                .split("\n")
                .map((line) => line.trim())
                .filter(Boolean),
              answer: answer.trim(),
            }
          : entry,
      );
      const updated = await api(`/api/plans/${plan.id}`, "PATCH", { exit_ticket: updatedList });
      onSave(updated, `Đã lưu câu ${item.id || `ET${index + 1}`} trong Phiếu kiểm tra nhanh.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="docx-inline-editor" onSubmit={submit}>
      <strong>Chỉnh sửa {item.id || `ET${index + 1}`}</strong>
      <label className="spaced-label">Câu hỏi</label>
      <textarea rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} autoFocus />
      <LiveMathPreview text={question} />
      <label className="spaced-label">Các phương án <small>Mỗi dòng 1 phương án</small></label>
      <textarea rows={4} value={optionsText} onChange={(e) => setOptionsText(e.target.value)} />
      <LiveMathPreview text={optionsText} />
      <label className="spaced-label">Đáp án (chỉ hiện ở Bản Giáo viên)</label>
      <textarea rows={2} value={answer} onChange={(e) => setAnswer(e.target.value)} />
      <LiveMathPreview text={answer} />
      <EditorActions saving={saving} error={error} onCancel={onCancel} />
    </form>
  );
}

function SimplePlanTextEditor({ plan, field, label, multiline = false, help = "", onSave, onCancel }) {
  const initial = Array.isArray(plan[field]) ? plan[field].join("\n") : plan[field] || "";
  const [text, setText] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const value = multiline
        ? text
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean)
        : text.trim();
      const updated = await api(`/api/plans/${plan.id}`, "PATCH", { [field]: value });
      onSave(updated, `Đã cập nhật ${label.toLowerCase()}.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="docx-inline-editor" onSubmit={submit}>
      <label>
        {label} {help && <small>{help}</small>}
      </label>
      <textarea rows={multiline ? 4 : 3} value={text} onChange={(e) => setText(e.target.value)} autoFocus />
      <LiveMathPreview text={text} />
      <EditorActions saving={saving} error={error} onCancel={onCancel} />
    </form>
  );
}

export default function DocxEditorView({
  plan,
  lesson,
  bloomInfo,
  docEdition,
  tierMeta,
  bloomMeta,
  resolveTaskBloom,
  allSources,
  onSavePlan,
  onOpenSource,
  onAskAi,
  onFixSpot,
  checkSpots,
  onIgnoreSpot,
  focusAnchor,
  activeEditRequest,
}) {
  const [editingKey, setEditingKey] = useState(null);
  const stageRef = useRef(null);
  const paperRef = useRef(null);
  const isStudent = docEdition === "student";
  const canEdit = !isStudent && plan?.id && plan.id !== "sample";
  const spotAt = (id) => {
    const spot = canEdit ? checkSpots.find((item) => item.id === id) : undefined;
    return spot && { ...spot, onAskAi: () => onFixSpot(spot), onIgnore: () => onIgnoreSpot(spot.key) };
  };

  function scrollElementIntoStage(el) {
    const stage = stageRef.current;
    if (!el || !stage) return;
    const fold = el.closest("details");
    if (fold) fold.open = true;
    const top = stage.scrollTop + (el.getBoundingClientRect().top - stage.getBoundingClientRect().top) - 24;
    stage.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
  }

  function jumpToAnchor(anchor) {
    setEditingKey(anchor);
    window.setTimeout(() => {
      scrollElementIntoStage(paperRef.current?.querySelector(`[data-check-anchor="${anchor}"]`));
    }, 40);
  }

  const shownPlanId = useRef(null);
  useEffect(() => {
    setEditingKey(null);
    const isNextVersion = Boolean(plan?.parent_id) && plan.parent_id === shownPlanId.current;
    shownPlanId.current = plan?.id;
    // After an edit, stay where the teacher was reading; show the changed activity if the AI edited it.
    if (!isNextVersion) {
      if (stageRef.current) stageRef.current.scrollTop = 0;
      return undefined;
    }
    if (!focusAnchor) return undefined;
    const timer = window.setTimeout(() => {
      const el = paperRef.current?.querySelector(`[data-check-anchor="${focusAnchor}"]`);
      if (!el) return;
      scrollElementIntoStage(el);
      el.classList.add("check-highlight");
      window.setTimeout(() => el.classList.remove("check-highlight"), 2500);
    }, 80);
    return () => window.clearTimeout(timer);
  }, [plan?.id, docEdition]);

  useEffect(() => {
    if (!activeEditRequest?.anchor || !paperRef.current) return undefined;
    const anchor = activeEditRequest.anchor;
    const timer = window.setTimeout(() => {
      stageRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
      const el = paperRef.current?.querySelector(`[data-check-anchor="${anchor}"], #${CSS.escape(anchor)}`);
      if (el) {
        scrollElementIntoStage(el);
        el.classList.add("check-highlight");
        window.setTimeout(() => el.classList.remove("check-highlight"), 1900);
      }
    }, 80);
    return () => window.clearTimeout(timer);
  }, [activeEditRequest?.nonce]);

  const tieredItems = [];
  for (const act of plan?.activities || []) {
    (act.tiers || []).forEach((task, tierIndex) => {
      tieredItems.push({ activity: act, task, tierIndex });
    });
  }
  const hasTiers = tieredItems.length > 0;
  const totalMinutes = (plan?.activities || []).reduce((sum, act) => sum + Number(act.minutes || 0), 0);
  const cleanTitle = String(plan?.title || "").normalize("NFC");
  const periodLabel =
    plan?.profile?.duration_min % 45 === 0
      ? `${String(plan.profile.duration_min / 45).padStart(2, "0")} tiết (${plan.profile.duration_min} phút)`
      : `${plan?.profile?.duration_min || 45} phút`;

  function finishSave(updated, _note) {
    setEditingKey(null);
    onSavePlan(updated);
  }

  if (!plan) return null;

  if (isStudent) {
    return (
      <div className="docx-stage" ref={stageRef}>
        <div className="docx-paper" ref={paperRef}>
          <div className="student-view-note">
            Đang xem đúng bản <strong>Phiếu Học sinh</strong>: đáp án và ghi chú giáo viên đã được ẩn, chỉ phiếu Hỗ trợ có một gợi ý. Chuyển sang <strong>Giáo án</strong> để xem đủ gợi ý và chỉnh sửa.
          </div>
          {hasTiers ? (
            tieredItems.map(({ activity, task }, idx) => {
              const [code, label] = tierMeta[task.tier] || ["?", task.tier];
              const bKey = resolveTaskBloom(task);
              const bMeta = bloomMeta[bKey] || bloomMeta.understand;
              return (
                <div key={`${activity.id}-${task.tier}-${idx}`} className="docx-box">
                  <div className="docx-box-title">
                    <div>PHIẾU HỌC TẬP SỐ {idx + 1} – MỨC {code} ({label.toUpperCase()})</div>
                    <div className="docx-box-sub">{cleanTitle}</div>
                    <div className="docx-box-sub">Họ và tên: ........................................ &nbsp; Lớp: .......... &nbsp; Nhóm: ..........</div>
                  </div>
                  <div className="docx-box-body">
                    {plan.shared_core_task && (
                      <p><strong>Nhiệm vụ chung cả lớp:</strong> <MathText text={plan.shared_core_task} /></p>
                    )}
                    <p><strong>Nhiệm vụ ({bMeta.moet}):</strong> <MathText text={activity.title} /></p>
                    <p className="docx-multiline"><MathText text={task.task} /></p>
                    {task.hints?.length > 0 && (
                      <div className="docx-hints">
                        <em>Gợi ý:</em>
                        <ul>
                          {task.hints.map((hint, hIdx) => (
                            <li key={hIdx}><MathText text={hint} /></li>
                          ))}
                        </ul>
                      </div>
                    )}
                    <p className="docx-write-line">Trả lời: {DOTS.slice(0, 88)}</p>
                    <p className="docx-write-line">{DOTS.slice(0, 100)}</p>
                  </div>
                </div>
              );
            })
          ) : (
            (plan.worksheet || []).map((entry, idx) => (
              <div key={idx} className="docx-box">
                <div className="docx-box-title">
                  <div>PHIẾU HỌC TẬP SỐ {idx + 1}</div>
                  <div className="docx-box-sub">{cleanTitle}</div>
                  <div className="docx-box-sub">Họ và tên: ........................................ &nbsp; Lớp: ..........</div>
                </div>
                <div className="docx-box-body">
                  <p className="docx-multiline"><MathText text={entry} /></p>
                  <p className="docx-write-line">Trả lời: {DOTS.slice(0, 88)}</p>
                </div>
              </div>
            ))
          )}
          {plan.exit_ticket?.length > 0 && (
            <div className="docx-box">
              <div className="docx-box-title">
                <div>PHIẾU KIỂM TRA NHANH CUỐI GIỜ (EXIT TICKET)</div>
                <div className="docx-box-sub">(Thời gian: 3–5 phút) · {cleanTitle}</div>
                <div className="docx-box-sub">Họ và tên: ........................................ &nbsp; Lớp: ..........</div>
              </div>
              <div className="docx-box-body">
                {plan.exit_ticket.map((item, idx) => (
                  <div key={item.id || idx} className="docx-et-item">
                    <p><strong>Câu {idx + 1}:</strong> <MathText text={item.question} /></p>
                    {item.options?.length > 0 && (
                      <ul className="docx-options">
                        {item.options.map((opt, oIdx) => <li key={oIdx}><MathText text={opt} /></li>)}
                      </ul>
                    )}
                    <p className="docx-write-line">Trả lời: {DOTS.slice(0, 84)}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="docx-stage" ref={stageRef}>
      <div className="docx-paper" ref={paperRef}>
        <div className="docx-hint-bar">
          {canEdit
            ? "Rê chuột vào mục cần đổi rồi bấm “Sửa”, hoặc nháy đúp."
            : "Đây là bản mẫu viết sẵn, chỉ để xem bố cục. Bấm “Tạo giáo án” ở cột trái để có giáo án của bạn."}
        </div>

        {/* Letterhead (Công văn 5512) */}
        <div className="docx-letterhead">
          <div>
            <strong>TRƯỜNG THPT ............................</strong>
            <div><strong>TỔ: TOÁN - TIN</strong></div>
            <div><em>Họ và tên GV: ........................</em></div>
          </div>
          <div className="center">
            <strong>CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM</strong>
            <div className="docx-underline"><strong>Độc lập - Tự do - Hạnh phúc</strong></div>
          </div>
        </div>

        {/* Title block */}
        <InlineEditFrame
          anchor="plan-title"
          editKey="plan-title"
          activeKey={editingKey}
          canEdit={canEdit}
          onStartEdit={setEditingKey}
          className="docx-title-block"
          editor={<TitleEditor plan={plan} onSave={finishSave} onCancel={() => setEditingKey(null)} />}
        >
          <p className="docx-kicker">KẾ HOẠCH BÀI DẠY</p>
          {lesson && (
            <p className="docx-kicker">
              CHƯƠNG {lesson.chapter}{lesson.lesson_id.endsWith("_REV") ? "" : ` · BÀI ${lesson.lesson_order}`}
            </p>
          )}
          <h3 className="docx-main-title"><MathText text={cleanTitle.toUpperCase()} /></h3>
          <p className="docx-sub-meta"><em>Môn học: Toán học; Lớp: 10 (Bộ sách Kết nối tri thức với cuộc sống)</em></p>
          <p className="docx-sub-meta"><em>Thời gian thực hiện: {periodLabel} · Sĩ số: {plan.profile.class_size} học sinh</em></p>
        </InlineEditFrame>

        {/* I. Objectives */}
        <section id="docx-sec-objectives" className="docx-section">
          <h4 className="docx-h1">I. MỤC TIÊU</h4>
          <CheckNote spot={spotAt("docx-sec-objectives")} />
          <InlineEditFrame
            anchor="objectives-section"
            spot={spotAt("objectives-section")}
            editKey="objectives-section"
            activeKey={editingKey}
            canEdit={canEdit}
            onStartEdit={setEditingKey}
            editor={<ObjectivesEditor plan={plan} onSave={finishSave} onCancel={() => setEditingKey(null)} />}
          >
            <p><strong>1. Về kiến thức:</strong></p>
            <ul className="docx-list">
              {bloomInfo?.objectives
                ? bloomInfo.objectives.map(({ level, items }) => (
                  <li key={level}>
                    <strong>{level}:</strong>{" "}
                    {items.length === 1 ? <MathText text={items[0]} /> : (
                      <ul className="docx-list">
                        {items.map((item) => <li key={item}><MathText text={item} /></li>)}
                      </ul>
                    )}
                  </li>
                ))
                : (plan.objectives || []).map((obj, idx) => <li key={idx}><MathText text={obj} /></li>)}
            </ul>
            {plan.shared_core_task && (
              <p><strong>Nhiệm vụ trọng tâm chung:</strong> <MathText text={plan.shared_core_task} /></p>
            )}
          </InlineEditFrame>
          <p><strong>2. Về năng lực:</strong></p>
          <ul className="docx-list">
            <li><strong>Tư duy và lập luận toán học:</strong> So sánh, phân tích và giải thích được từng bước làm trong các nhiệm vụ của bài.</li>
            <li><strong>Giao tiếp toán học:</strong> Sử dụng đúng thuật ngữ, kí hiệu toán học khi trình bày lời giải, thảo luận nhóm và báo cáo kết quả.</li>
            <li><strong>Giải quyết vấn đề toán học:</strong> Lựa chọn được cách giải phù hợp cho nhiệm vụ được giao và kiểm tra lại kết quả.</li>
          </ul>
          <p><strong>3. Về phẩm chất:</strong> Chăm chỉ, trung thực khi báo cáo kết quả và có trách nhiệm khi hợp tác nhóm.</p>
        </section>

        {/* II. Equipment */}
        <section className="docx-section">
          <h4 className="docx-h1">II. THIẾT BỊ DẠY HỌC VÀ HỌC LIỆU</h4>
          <ul className="docx-list">
            <li><strong>Giáo viên:</strong> SGK Toán 10 KNTT, kế hoạch bài dạy, {plan.profile.equipment || "bảng và máy chiếu"}, phiếu học tập 3 mức.</li>
            <li><strong>Học sinh:</strong> SGK, vở ghi, dụng cụ học tập, máy tính cầm tay{plan.profile.learning_gap && <>; phần còn yếu cần ôn: <MathText text={lowerFirst(plan.profile.learning_gap)} /></>}.</li>
            <li><strong>Đặc điểm lớp học:</strong> {plan.profile.class_size} học sinh (A – Hỗ trợ: {plan.profile.support_pct}% · B – Tiêu chuẩn: {plan.profile.standard_pct}% · C – Mở rộng: {plan.profile.extension_pct}%).</li>
          </ul>
        </section>

        {/* III. Teaching Progress */}
        <section id="docx-sec-activities" className="docx-section">
          <h4 className="docx-h1">III. TIẾN TRÌNH DẠY HỌC</h4>
          <CheckNote spot={spotAt("docx-sec-activities")} />
          {(plan.activities || []).map((act, idx) => (
            <InlineEditFrame
              key={act.id}
              anchor={`activity-${act.id}`}
              editKey={`activity-${act.id}`}
              activeKey={editingKey}
              canEdit={canEdit}
              onStartEdit={setEditingKey}
              spot={spotAt(`activity-${act.id}`)}
              onAskAi={() => onAskAi(act.id, "")}
              className="docx-activity"
              editor={
                <ActivityEditor
                  plan={plan}
                  activity={act}
                  onSave={finishSave}
                  onCancel={() => setEditingKey(null)}
                />
              }
            >
              <p className="docx-h2">
                <strong>{idx + 1}. Hoạt động {idx + 1}: {phaseDisplayTitle(act.phase)} – {act.minutes} phút</strong>
              </p>
              <p><strong><em>Nội dung: <MathText text={act.title} /></em></strong></p>
              <p className="docx-indent"><strong>a) Mục tiêu:</strong> <MathText text={activityGoal(act, plan, lesson)} /></p>
              <p className="docx-indent"><strong>b) Nội dung:</strong> <MathText text={act.description} /></p>
              {act.shared_core && (
                <p className="docx-indent2"><em>+ Nhiệm vụ chung cả lớp:</em> <MathText text={act.shared_core} /></p>
              )}
              <p className="docx-indent"><strong>c) Sản phẩm:</strong> <MathText text={act.expected_product || "Bài làm và câu trả lời đúng trọng tâm."} /></p>
              <p className="docx-indent"><strong>d) Tổ chức thực hiện:</strong></p>
              <p className="docx-indent2"><em>- Giáo viên:</em> <MathText text={act.teacher_action || "Chuyển giao nhiệm vụ, theo dõi và chốt kiến thức."} /></p>
              <p className="docx-indent2"><em>- Học sinh:</em> <MathText text={act.student_action || "Thực hiện nhiệm vụ và báo cáo kết quả."} /></p>
              {act.source_chunk_ids?.length > 0 && (
                <div className="docx-src-row">
                  {act.source_chunk_ids.map((cid) => (
                    <button key={cid} type="button" className="source-chip tiny" title={cid} onClick={() => onOpenSource(cid)}>
                      SGK: {sourceLabel(cid)}
                    </button>
                  ))}
                </div>
              )}
            </InlineEditFrame>
          ))}
          <p className="docx-footnote">
            <em>Phân bổ thời gian: {totalMinutes} phút hoạt động + {plan.buffer_min} phút dự phòng / {plan.profile.duration_min} phút tiết học.</em>
          </p>
        </section>

        {/* IV. Differentiated Worksheets & Exit Ticket */}
        <section id="docx-sec-worksheets" className="docx-section">
          <h4 className="docx-h1">IV. HỒ SƠ DẠY HỌC (PHIẾU HỌC TẬP)</h4>
          <CheckNote spot={spotAt("docx-sec-worksheets")} />
          {hasTiers ? (
            tieredItems.map(({ activity, task, tierIndex }, idx) => {
              const [code, label] = tierMeta[task.tier] || ["?", task.tier];
              const bKey = resolveTaskBloom(task);
              const bMeta = bloomMeta[bKey] || bloomMeta.understand;
              const anchor = `tier-${task.tier}`;
              return (
                <InlineEditFrame
                  key={`${activity.id}-${task.tier}-${idx}`}
                  anchor={anchor}
                  editKey={anchor}
                  activeKey={editingKey}
                  canEdit={canEdit}
                  onStartEdit={setEditingKey}
                  className="docx-box"
                  spot={spotAt(anchor)}
                  onAskAi={() => onAskAi(activity.id, `Mức ${code}: `)}
                  editLabel="Sửa"
                  editor={
                    <TierEditor
                      plan={plan}
                      activity={activity}
                      tierIndex={tierIndex}
                      task={task}
                      tierLabel={`Mức ${code} — ${label}`}
                      onSave={finishSave}
                      onCancel={() => setEditingKey(null)}
                    />
                  }
                >
                  <div className="docx-box-title">
                    <div>PHIẾU HỌC TẬP SỐ {idx + 1} – MỨC {code} ({label.toUpperCase()})</div>
                    <div className="docx-box-sub">{bMeta.badge} · <MathText text={activity.title} /></div>
                  </div>
                  <div className="docx-box-body">
                    <p className="docx-multiline"><MathText text={task.task} /></p>
                    {task.hints?.length > 0 && (
                      <div className="docx-hints">
                        <em>Gợi ý:</em>
                        <ul>
                          {task.hints.map((hint, hIdx) => <li key={hIdx}><MathText text={hint} /></li>)}
                        </ul>
                      </div>
                    )}
                    {task.expected_product && (
                      <p><strong>Sản phẩm dự kiến:</strong> <MathText text={task.expected_product} /></p>
                    )}
                  </div>
                </InlineEditFrame>
              );
            })
          ) : (
            (plan.worksheet || []).map((entry, idx) => (
              <div key={idx} className="docx-box">
                <div className="docx-box-title"><div>PHIẾU HỌC TẬP SỐ {idx + 1}</div></div>
                <div className="docx-box-body"><p className="docx-multiline"><MathText text={entry} /></p></div>
              </div>
            ))
          )}

          {plan.exit_ticket?.length > 0 && (
            <div className="docx-box" data-check-anchor="exit-section">
              <div className="docx-box-title">
                <div>PHIẾU KIỂM TRA NHANH CUỐI GIỜ (EXIT TICKET)</div>
                <div className="docx-box-sub">(Thời gian: 3–5 phút)</div>
              </div>
              <div className="docx-box-body">
                <CheckNote spot={spotAt("exit-section")} />
                {plan.exit_ticket.map((item, idx) => {
                  const eid = item.id || `ET${idx + 1}`;
                  const bMeta = bloomMeta[item.bloom_level] || bloomMeta.understand;
                  const anchor = `exit-${eid}`;
                  return (
                    <InlineEditFrame
                      key={eid}
                      anchor={anchor}
                      editKey={anchor}
                      activeKey={editingKey}
                      canEdit={canEdit}
                      onStartEdit={setEditingKey}
                      spot={spotAt(anchor)}
                      className="docx-et-item"
                      editLabel={`Sửa ${eid}`}
                      editor={
                        <ExitTicketEditor
                          plan={plan}
                          index={idx}
                          item={item}
                          onSave={finishSave}
                          onCancel={() => setEditingKey(null)}
                        />
                      }
                    >
                      <p><strong>Câu {idx + 1} ({eid} · {bMeta.badge}):</strong> <MathText text={item.question} /></p>
                      {item.options?.length > 0 && (
                        <ul className="docx-options">
                          {item.options.map((opt, oIdx) => <li key={oIdx}><MathText text={opt} /></li>)}
                        </ul>
                      )}
                    </InlineEditFrame>
                  );
                })}
              </div>
            </div>
          )}
        </section>

        {/* V. Teacher Answer Key */}
        <section id="docx-sec-answers" className="docx-section">
          <h4 className="docx-h1">V. ĐÁP ÁN DÀNH CHO GIÁO VIÊN</h4>
          <InlineEditFrame
            anchor="answer-main"
            spot={spotAt("answer-main")}
            editKey="answer-main"
            activeKey={editingKey}
            canEdit={canEdit}
            onStartEdit={setEditingKey}
            editor={
              <SimplePlanTextEditor
                plan={plan}
                field="answer"
                label="Đáp án trọng tâm chung"
                onSave={finishSave}
                onCancel={() => setEditingKey(null)}
              />
            }
          >
            <p><strong>1. Đáp án trọng tâm chung:</strong></p>
            <p className="docx-indent docx-multiline"><MathText text={plan.answer || "Chưa có đáp án tổng hợp."} /></p>
          </InlineEditFrame>

          {tieredItems.map(({ task }, idx) => {
            const [code, label] = tierMeta[task.tier] || ["?", task.tier];
            return (
              <div key={`ans-${task.tier}-${idx}`} className="docx-answer-row">
                <div className="docx-answer-head">
                  <strong>{idx + 2}. Đáp án Phiếu Mức {code} ({label}):</strong>
                  {canEdit && (
                    <button
                      type="button"
                      className="docx-inline-jump"
                      onClick={() => jumpToAnchor(`tier-${task.tier}`)}
                    >
                      ✎ Sửa ở Phiếu Mức {code}
                    </button>
                  )}
                </div>
                <p className="docx-indent docx-multiline"><MathText text={task.answer || "—"} /></p>
              </div>
            );
          })}

          {plan.exit_ticket?.length > 0 && (
            <div className="docx-answer-row">
              <strong>Đáp án Phiếu kiểm tra nhanh (Exit Ticket):</strong>
              {plan.exit_ticket.map((item, idx) => {
                const eid = item.id || `ET${idx + 1}`;
                return (
                  <div key={`et-ans-${eid}`} className="docx-indent docx-et-ans">
                    <span><strong>{eid}:</strong> <MathText text={item.answer || "—"} /></span>
                    {canEdit && (
                      <button
                        type="button"
                        className="docx-inline-jump"
                        onClick={() => jumpToAnchor(`exit-${eid}`)}
                      >
                        ✎ Sửa
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* VI. Bloom Matrix & Rubric */}
        <details id="docx-sec-bloom" className="docx-section docx-fold">
          <summary className="docx-h1">VI. KIỂM TRA, ĐÁNH GIÁ THEO THANG ĐO BLOOM</summary>
          {bloomInfo?.matrix?.length > 0 ? (
            <div className="table-scroll">
              <table className="docx-table">
                <thead>
                  <tr>
                    <th>Mục tiêu</th>
                    <th>Mức nhận thức</th>
                    <th>Hoạt động / Mức</th>
                    <th>Tiêu chí đạt</th>
                  </tr>
                </thead>
                <tbody>
                  {bloomInfo.matrix.map((row) => (
                    <tr key={row.objective}>
                      <td><MathText text={row.objective} /></td>
                      <td>{row.bloom_label}</td>
                      <td>{row.activities_or_tiers}</td>
                      <td>{row.assessment_criteria}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="docx-footnote"><em>Đang tải ma trận Bloom…</em></p>
          )}
          {bloomInfo?.rubric?.length > 0 && (
            <div className="table-scroll">
              <table className="docx-table">
                <thead>
                  <tr>
                    <th>Mức độ</th>
                    <th>Bậc Bloom</th>
                    <th>Tiêu chí đánh giá</th>
                    <th>Định hướng tiếp theo</th>
                  </tr>
                </thead>
                <tbody>
                  {bloomInfo.rubric.map((row) => (
                    <tr key={row.level}>
                      <td><strong>{row.level}</strong></td>
                      <td>{row.bloom_range}</td>
                      <td>{row.criteria}</td>
                      <td>{row.next_step}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </details>

        {/* VII. Live Pivot */}
        <details id="docx-sec-pivot" className="docx-section docx-fold">
          <summary className="docx-h1">VII. PHƯƠNG ÁN ĐIỀU CHỈNH KHI LÊN LỚP (LIVE PIVOT)</summary>
          <InlineEditFrame
            anchor="pivot-section"
            spot={spotAt("pivot-section")}
            editKey="pivot-section"
            activeKey={editingKey}
            canEdit={canEdit}
            onStartEdit={setEditingKey}
            editor={
              <SimplePlanTextEditor
                plan={plan}
                field="pivot_rules"
                label="Phương án điều phối linh hoạt"
                help="Mỗi dòng là một phương án"
                multiline
                onSave={finishSave}
                onCancel={() => setEditingKey(null)}
              />
            }
          >
            {plan.pivot_rules?.length > 0 ? (
              <ul className="docx-list">
                {plan.pivot_rules.map((rule, idx) => <li key={idx}><MathText text={rule} /></li>)}
              </ul>
            ) : (
              <p className="docx-footnote"><em>Chưa có phương án điều phối linh hoạt.</em></p>
            )}
          </InlineEditFrame>
        </details>

        {/* VIII. Sources */}
        <details id="docx-sec-sources" className="docx-section docx-fold">
          <summary className="docx-h1">VIII. NGUỒN SGK THAM CHIẾU</summary>
          {allSources.length === 0 ? (
            <p className="docx-footnote"><em>Giáo án này chưa có trích dẫn SGK.</em></p>
          ) : (
            <div className="source-chips large">
              {allSources.map((cid) => (
                <button key={cid} type="button" className="source-chip" title={cid} onClick={() => onOpenSource(cid)}>
                  {sourceLabel(cid)}
                </button>
              ))}
            </div>
          )}
        </details>
      </div>
    </div>
  );
}
