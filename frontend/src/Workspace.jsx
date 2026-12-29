import { useEffect, useMemo, useRef, useState } from "react";
import { api, exportUrl } from "./api";
import { buildChecks } from "./checks";
import DocxEditorView, { phaseDisplayTitle } from "./DocxEditorView";
import MathText from "./MathText";
import Parabola from "./Parabola";

const groups = [
  ["support", "support_pct", "Hỗ trợ"],
  ["standard", "standard_pct", "Tiêu chuẩn"],
  ["extension", "extension_pct", "Mở rộng"],
];
const DURATION_PRESETS = [45, 90];
const DISTRIBUTION_PRESETS = [
  { id: "support", label: "Nhiều em cần hỗ trợ", support_pct: 50, standard_pct: 40, extension_pct: 10 },
  { id: "balanced", label: "Cân bằng", support_pct: 30, standard_pct: 50, extension_pct: 20 },
  { id: "advanced", label: "Nhiều em khá giỏi", support_pct: 10, standard_pct: 50, extension_pct: 40 },
];

// Same rounding as the lesson-writing step, so the page and the plan name the same group sizes.
function studentsPerGroup(profile) {
  const size = Number(profile.class_size) || 0;
  const support = Math.round((size * Number(profile.support_pct)) / 100);
  const extension = Math.round((size * Number(profile.extension_pct)) / 100);
  return { support, standard: Math.max(0, size - support - extension), extension };
}

// The server reports no progress. These are typical start times, so steps are shown as expected, never as done.
const GENERATION_STAGES = [
  [0, "Tìm nội dung SGK"],
  [4, "Soạn giáo án"],
  [15, "Giải lại đáp án"],
  [40, "Phản biện và sửa lỗi"],
];

function formatDuration(seconds) {
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return minutes > 0 ? `${minutes} phút ${String(rest).padStart(2, "0")} giây` : `${rest} giây`;
}

const FIX_STAGES = [
  [0, "AI đang giải lại và sửa các chỗ được báo"],
  [12, "Kiểm tra lại đáp án và giáo án"],
];
const FIX_AGAIN_STAGES = [
  [0, "Còn chỗ chưa đúng, AI đang sửa thêm một lần"],
  [12, "Kiểm tra lại đáp án và giáo án"],
];
const EDIT_NOTE = "Thường dưới 1 phút, có lúc lâu hơn vì phải chờ lượt gọi AI.";
const EDIT_STAGES = [
  [0, "AI đang viết lại phần này"],
  [4, "Kiểm tra lại đáp án và giáo án"],
];

function GenerationProgress({ stages = GENERATION_STAGES, note = "Thường mất 2–4 phút. Bạn cứ để trang này mở." }) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const startedAt = Date.now();
    const timer = window.setInterval(() => setElapsed(Math.round((Date.now() - startedAt) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const current = stages.filter(([start]) => elapsed >= start).length - 1;
  return (
    <div className="progress-card" role="status">
      <strong>{stages[current][1]}…</strong>
      <div className="progress-steps" aria-hidden="true">
        {stages.map(([, label], idx) => <span key={label} className={idx <= current ? "on" : ""} />)}
      </div>
      <p><span aria-hidden="true">{formatDuration(elapsed)} · </span>{note}</p>
    </div>
  );
}

const previewTabs = {
  activities: "Tiến trình",
  objectives: "Mục tiêu & Điều phối",
  worksheet: "Phiếu 3 tầng",
  sources: "Nguồn SGK",
  audit: "Kiểm định",
};
const LEARNING_GAP_LIMIT = 350;

// Keep what the teacher typed. Text this panel filled in earlier is replaced; ticked gaps are added.
function mergeLearningGap(current, suggested, ticked, lastApplied) {
  const own = (current || "").trim();
  if (!own || own === lastApplied) return suggested || own;
  if (ticked.length === 0) return own;
  let merged = own;
  for (const gap of ticked) {
    if (merged.toLowerCase().includes(gap.toLowerCase())) continue;
    if (merged.length + gap.length + 2 > LEARNING_GAP_LIMIT) break;
    merged = `${merged}; ${gap}`;
  }
  return merged;
}

const equipmentOptions = ["Bảng và máy chiếu", "Bảng lớp", "Phiếu học tập in sẵn"];
const tierMeta = {
  support: ["A", "Hỗ trợ"],
  standard: ["B", "Tiêu chuẩn"],
  extension: ["C", "Mở rộng"],
};
const bloomMeta = {
  remember: { moet: "Nhận biết", badge: "Nhận biết · Bloom 1" },
  understand: { moet: "Thông hiểu", badge: "Thông hiểu · Bloom 2" },
  apply: { moet: "Vận dụng", badge: "Vận dụng · Bloom 3" },
  analyze: { moet: "Vận dụng cao", badge: "Vận dụng cao · Bloom 4" },
  evaluate: { moet: "Vận dụng cao", badge: "Vận dụng cao · Bloom 5" },
  create: { moet: "Vận dụng cao", badge: "Vận dụng cao · Bloom 6" },
};
const defaultTierBloom = {
  support: "understand",
  standard: "apply",
  extension: "analyze",
};
function resolveTaskBloom(task) {
  if (task?.bloom_level && bloomMeta[task.bloom_level]) return task.bloom_level;
  return defaultTierBloom[task?.tier] || "understand";
}
const statusLabels = {
  VERIFIED: "Qua kiểm định tự động",
  DRAFT: "Bản nháp",
  NEEDS_REVIEW: "Cần rà soát",
};
const perspectiveLabels = {
  support: "Nhóm A · Hỗ trợ",
  standard: "Nhóm B · Tiêu chuẩn",
  extension: "Nhóm C · Mở rộng",
  teacher: "Giáo viên điều phối",
};
const severityLabels = {
  critical: "Chặn",
  major: "Quan trọng",
  minor: "Nhẹ",
};

const HAS_MATH_SYNTAX_RE = /\$|\\[a-zA-Z]+|\^|_|(?:sqrt|frac)\s*[\[{]/;

function LiveMathPreview({ label = "Xem trước công thức đã biên dịch", text, alwaysShow = false }) {
  const clean = String(text || "").trim();
  if (!clean) return null;
  if (!alwaysShow && !HAS_MATH_SYNTAX_RE.test(clean)) return null;
  return (
    <div className="live-math-preview" aria-live="polite">
      <small>{label}</small>
      <div><MathText text={clean} /></div>
    </div>
  );
}

function Feedback({ message }) {
  if (!message) return null;
  return <p className={message.error ? "feedback error" : "feedback"} role="status">{message.text}</p>;
}

function NumberField({ id, name, label, unit, value, min, max, onChange, indicator = false }) {
  return (
    <div>
      <label htmlFor={id}>{indicator && <i aria-hidden="true" />}{label}</label>
      <div className="with-unit">
        <input id={id} name={name} type="number" min={min} max={max} value={value} onChange={onChange} required />
        <span>{unit}</span>
      </div>
    </div>
  );
}

function DiagnosticPanel({ selectedLessonId, currentLesson, profile, setProfile, clearMessage }) {
  const [quiz, setQuiz] = useState(null);
  const [loadingQuiz, setLoadingQuiz] = useState(false);
  const [lowCount, setLowCount] = useState(Math.round((profile.class_size * profile.support_pct) / 100));
  const [midCount, setMidCount] = useState(Math.round((profile.class_size * profile.standard_pct) / 100));
  const [highCount, setHighCount] = useState(
    Math.max(
      0,
      profile.class_size -
        Math.round((profile.class_size * profile.support_pct) / 100) -
        Math.round((profile.class_size * profile.standard_pct) / 100),
    ),
  );
  const [selectedGaps, setSelectedGaps] = useState([]);
  const [calibrating, setCalibrating] = useState(false);
  const [resultNote, setResultNote] = useState(null);
  const appliedGapRef = useRef("");

  useEffect(() => {
    setQuiz(null);
    setSelectedGaps([]);
    setResultNote(null);
  }, [selectedLessonId]);

  const gapCandidates = useMemo(() => {
    const items = [];
    const seen = new Set();
    const push = (val) => {
      const clean = String(val || "").trim();
      if (!clean) return;
      const key = clean.toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      items.push(clean);
    };
    for (const q of quiz?.questions || []) push(q.misconception_target);
    for (const m of currentLesson?.common_misconceptions || []) push(m);
    for (const p of currentLesson?.prerequisite_concepts || []) push(p);
    return items.slice(0, 6);
  }, [quiz, currentLesson]);

  function toggleGap(gap) {
    setSelectedGaps((prev) => (prev.includes(gap) ? prev.filter((item) => item !== gap) : [...prev, gap]));
  }

  async function generateQuiz() {
    setLoadingQuiz(true);
    setResultNote(null);
    try {
      const data = await api(`/api/lessons/${encodeURIComponent(selectedLessonId)}/diagnostic`, "POST");
      setQuiz(data);
      setResultNote({
        text: `Đã sinh ${data.questions?.length || 0} câu chẩn đoán 5 phút (${data.source_mode === "llm" ? "AI bám SGK" : "chuẩn đề cương"}).`,
      });
    } catch (error) {
      setResultNote({ text: error.message, error: true });
    } finally {
      setLoadingQuiz(false);
    }
  }

  async function applyCalibration() {
    const total = Number(lowCount) + Number(midCount) + Number(highCount);
    if (total < 1 || total > 100) {
      setResultNote({ text: "Tổng số học sinh phải từ 1 đến 100.", error: true });
      return;
    }
    setCalibrating(true);
    setResultNote(null);
    try {
      const cal = await api("/api/diagnostic/calibrate", "POST", {
        lesson_id: selectedLessonId,
        low_count: Number(lowCount),
        mid_count: Number(midCount),
        high_count: Number(highCount),
        missed_misconceptions: selectedGaps,
      });
      setProfile((prev) => ({
        ...prev,
        class_size: cal.class_size,
        support_pct: cal.support_pct,
        standard_pct: cal.standard_pct,
        extension_pct: cal.extension_pct,
        learning_gap: mergeLearningGap(prev.learning_gap, cal.learning_gap_text, selectedGaps, appliedGapRef.current),
      }));
      appliedGapRef.current = cal.learning_gap_text;
      clearMessage();
      setResultNote({ text: cal.bloom_readiness_summary });
    } catch (error) {
      setResultNote({ text: error.message, error: true });
    } finally {
      setCalibrating(false);
    }
  }

  return (
    <details className="diagnostic-box">
      <summary>
        Khảo sát 5 phút đầu giờ
      </summary>
      <div className="diagnostic-body">
        <p className="muted-note">
          Dùng khi chưa rõ sức học của lớp. Cho lớp làm 4 câu ngắn, nhập số em theo số câu đúng, trang sẽ tự chia 3 nhóm. Không nhập tên học sinh.
        </p>
        <button type="button" className="secondary-button" disabled={loadingQuiz} onClick={generateQuiz}>
          {loadingQuiz ? "Đang soạn câu hỏi…" : "Soạn 4 câu khảo sát"}
        </button>

        {quiz?.questions?.length > 0 && (
          <div className="diag-quiz-list">
            {quiz.questions.map((q) => {
              const b = bloomMeta[q.bloom_level] || bloomMeta.understand;
              return (
                <article key={q.id} className="diag-question">
                  <div className="diag-q-head">
                    <strong>{q.id}</strong>
                    <span className={`bloom-badge bloom-${q.bloom_level || "understand"}`}>{b.badge}</span>
                  </div>
                  <p><MathText text={q.question} /></p>
                  {q.options?.length > 0 && (
                    <ul>
                      {q.options.map((opt, idx) => (
                        <li key={idx}><MathText text={opt} /></li>
                      ))}
                    </ul>
                  )}
                  <details className="diag-answer">
                    <summary>Đáp án GV</summary>
                    <p><MathText text={q.answer} /></p>
                  </details>
                </article>
              );
            })}
          </div>
        )}

        <div className="diag-calibrate">
          <span className="picker-label">Số em theo số câu làm đúng</span>
          <div className="three-fields">
            <NumberField
              id="diag-low"
              name="diag_low"
              label="Đúng 0–1 câu"
              unit="HS"
              min={0}
              max={100}
              value={lowCount}
              onChange={(e) => setLowCount(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : 0)}
            />
            <NumberField
              id="diag-mid"
              name="diag_mid"
              label="Đúng 2–3 câu"
              unit="HS"
              min={0}
              max={100}
              value={midCount}
              onChange={(e) => setMidCount(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : 0)}
            />
            <NumberField
              id="diag-high"
              name="diag_high"
              label="Đúng cả 4"
              unit="HS"
              min={0}
              max={100}
              value={highCount}
              onChange={(e) => setHighCount(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : 0)}
            />
          </div>
          {gapCandidates.length > 0 && (
            <div className="diag-gaps">
              <span className="picker-label">Lỗi sai / kiến thức nền nhiều HS vướng:</span>
              {gapCandidates.map((gap) => (
                <label key={gap} className="objective-check">
                  <input type="checkbox" checked={selectedGaps.includes(gap)} onChange={() => toggleGap(gap)} />
                  <span><MathText text={gap} /></span>
                </label>
              ))}
            </div>
          )}
          <button type="button" className="secondary-button diag-apply" disabled={calibrating} onClick={applyCalibration}>
            {calibrating ? "Đang tính…" : "Chia nhóm theo kết quả này"}
          </button>
        </div>
        <Feedback message={resultNote} />
      </div>
    </details>
  );
}

function Settings({
  syllabus,
  selectedLessonId,
  setSelectedLessonId,
  selectedObjectives,
  setSelectedObjectives,
  naturalRequest,
  setNaturalRequest,
  profile,
  setProfile,
  loading,
  generating,
  onGenerate,
  message,
  clearMessage,
}) {
  const ratio = groups.reduce((total, [, key]) => total + Number(profile[key]), 0);
  const currentLesson = useMemo(
    () => syllabus.find((item) => item.lesson_id === selectedLessonId) || null,
    [syllabus, selectedLessonId],
  );
  const vol1Lessons = useMemo(() => syllabus.filter((item) => item.volume === 1), [syllabus]);
  const vol2Lessons = useMemo(() => syllabus.filter((item) => item.volume === 2), [syllabus]);
  const activeDistPreset = useMemo(
    () =>
      DISTRIBUTION_PRESETS.find(
        (preset) =>
          Number(profile.support_pct) === preset.support_pct &&
          Number(profile.standard_pct) === preset.standard_pct &&
          Number(profile.extension_pct) === preset.extension_pct,
      ) || null,
    [profile.support_pct, profile.standard_pct, profile.extension_pct],
  );
  const [customDuration, setCustomDuration] = useState(false);
  const showDurationInput = customDuration || !DURATION_PRESETS.includes(Number(profile.duration_min));
  const groupSizes = studentsPerGroup(profile);

  function renderLessonOption(item) {
    return (
      <option key={item.lesson_id} value={item.lesson_id}>
        Ch.{item.chapter} · {item.lesson_id.endsWith("_REV") ? item.title : `Bài ${item.lesson_order}: ${item.title}`}
      </option>
    );
  }

  function handleLessonChange(event) {
    const nextId = event.target.value;
    setSelectedLessonId(nextId);
    const found = syllabus.find((item) => item.lesson_id === nextId);
    if (found) {
      setSelectedObjectives(found.objectives.map((o) => o.text));
    }
    // What the class must review belongs to the lesson, and this field is in a closed box.
    setProfile((previous) => ({ ...previous, learning_gap: "" }));
    clearMessage();
  }

  function applyDuration(minutes) {
    setCustomDuration(false);
    setProfile((previous) => ({ ...previous, duration_min: minutes }));
    clearMessage();
  }

  function applyDistributionPreset(preset) {
    setProfile((previous) => ({
      ...previous,
      support_pct: preset.support_pct,
      standard_pct: preset.standard_pct,
      extension_pct: preset.extension_pct,
    }));
    clearMessage();
  }

  function toggleObjective(text) {
    setSelectedObjectives((prev) => (
      prev.includes(text) ? prev.filter((item) => item !== text) : [...prev, text]
    ));
  }

  function change(event) {
    const { name, value, type, valueAsNumber } = event.target;
    setProfile((previous) => ({ ...previous, [name]: type === "number" && value !== "" ? valueAsNumber : value }));
    clearMessage();
  }

  return (
    <section className="card settings" aria-labelledby="settings-title">
      <h2 id="settings-title" className="sr-only">Thiết lập tiết học</h2>
      <form id="plan-form" onSubmit={onGenerate}>
        <h3 className="form-step"><span aria-hidden="true">1</span>Bài dạy</h3>
        <label htmlFor="lesson" className="sr-only">Bài học hoặc ôn chương</label>
        {syllabus.length > 0 ? (
          <select id="lesson" className="lesson-select" value={selectedLessonId} onChange={handleLessonChange}>
            {vol1Lessons.length > 0 && (
              <optgroup label="Tập 1 (Ch. I, II, V)">
                {vol1Lessons.map(renderLessonOption)}
              </optgroup>
            )}
            {vol2Lessons.length > 0 && (
              <optgroup label="Tập 2 (Ch. VI, VIII, IX)">
                {vol2Lessons.map(renderLessonOption)}
              </optgroup>
            )}
          </select>
        ) : (
          <input id="lesson" className="lesson-select" value="Bài 16 · Hàm số bậc hai" readOnly />
        )}
        <div className="duration-row" role="group" aria-label="Thời lượng tiết học">
          {DURATION_PRESETS.map((minutes) => {
            const active = !showDurationInput && Number(profile.duration_min) === minutes;
            return (
              <button
                key={minutes}
                type="button"
                className={`preset-pill${active ? " active" : ""}`}
                aria-pressed={active}
                onClick={() => applyDuration(minutes)}
              >
                {minutes} phút
              </button>
            );
          })}
          {showDurationInput ? (
            <div className="with-unit">
              <input
                name="duration_min"
                type="number"
                min={30}
                max={120}
                value={profile.duration_min}
                onChange={change}
                aria-label="Số phút của tiết học"
                autoFocus={customDuration}
                required
              />
              <span>phút</span>
            </div>
          ) : (
            <button type="button" className="preset-pill" onClick={() => setCustomDuration(true)}>Khác</button>
          )}
        </div>

        <h3 className="form-step"><span aria-hidden="true">2</span>Lớp của bạn</h3>
        <div className="class-size-row">
          <label htmlFor="size">Sĩ số</label>
          <div className="with-unit">
            <input id="size" name="class_size" type="number" min={1} max={100} value={profile.class_size} onChange={change} required />
            <span>em</span>
          </div>
        </div>
        <div className="preset-grid" role="group" aria-label="Sức học của lớp">
          {DISTRIBUTION_PRESETS.map((preset) => {
            const active = activeDistPreset?.id === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                className={`preset-card${active ? " active" : ""}`}
                aria-pressed={active}
                onClick={() => applyDistributionPreset(preset)}
              >
                {preset.label}
              </button>
            );
          })}
        </div>
        <div className="class-split">
          <div className="distribution-bar" aria-hidden="true">
            {groups.map(([id, key]) => <span key={id} hidden={Number(profile[key]) <= 0} style={{ flexGrow: Math.min(100, Math.max(0, Number(profile[key]))) }} />)}
          </div>
          <ul>
            {groups.map(([id, key, label]) => (
              <li key={id} className={`split-${id}`}><strong>{groupSizes[id]}</strong> {label}</li>
            ))}
          </ul>
          <p>Mỗi nhóm có một phiếu bài tập riêng (nhóm 0% thì không có phiếu). Tỉ lệ này đổi cách chia nhóm và số em nhận từng phiếu, không đổi số câu hỏi.</p>
        </div>

        <h3 className="form-step"><span aria-hidden="true">3</span><label htmlFor="natural-request">Ghi chú thêm <small>không bắt buộc</small></label></h3>
        <textarea
          id="natural-request"
          rows={2}
          maxLength={600}
          value={naturalRequest}
          onChange={(event) => setNaturalRequest(event.target.value)}
          placeholder="Ví dụ: Nhiều em hay nhầm dấu ở tọa độ đỉnh, thêm bài thực tế"
        />
        <LiveMathPreview text={naturalRequest} />

        <button className="primary generate" type="submit" disabled={loading || generating}>
          {generating ? "Đang tạo giáo án…" : "Tạo giáo án"}
        </button>
        {generating && <GenerationProgress />}
        <Feedback message={message} />

        <details className="diagnostic-box advanced-box">
          <summary>Tùy chỉnh thêm</summary>
          <div className="diagnostic-body">
            {currentLesson && currentLesson.objectives?.length > 0 && (
              <div className="objectives-picker">
                <span className="picker-label">Mục tiêu muốn dạy ({selectedObjectives.length}/{currentLesson.objectives.length})</span>
                {currentLesson.objectives.map((obj) => (
                  <label key={obj.id} className="objective-check">
                    <input
                      type="checkbox"
                      checked={selectedObjectives.includes(obj.text)}
                      onChange={() => toggleObjective(obj.text)}
                    />
                    <span><MathText text={obj.text} /></span>
                  </label>
                ))}
              </div>
            )}
            <div>
              <label htmlFor="equipment">Thiết bị</label>
              <select name="equipment" id="equipment" value={profile.equipment} onChange={change}>
                {equipmentOptions.map((option) => <option key={option}>{option}</option>)}
              </select>
            </div>
            <fieldset className="distribution">
              <legend>Tỉ lệ từng nhóm <output className={ratio !== 100 ? "invalid" : undefined}>{ratio}%</output></legend>
              <div className="three-fields">
                {groups.map(([id, key, label]) => (
                  <NumberField key={id} id={id} name={key} label={label} unit="%" min={0} max={100} value={profile[key]} onChange={change} indicator />
                ))}
              </div>
            </fieldset>
            <div>
              <label htmlFor="learning-gap">Kiến thức cần ôn lại</label>
              <textarea
                id="learning-gap"
                name="learning_gap"
                rows={2}
                maxLength={350}
                value={profile.learning_gap}
                onChange={change}
                placeholder="Ví dụ: Đọc tọa độ điểm trên đồ thị, phân biệt quy tắc cộng/nhân"
              />
              <LiveMathPreview text={profile.learning_gap} />
            </div>
          </div>
        </details>

        <DiagnosticPanel
          selectedLessonId={selectedLessonId}
          currentLesson={currentLesson}
          profile={profile}
          setProfile={setProfile}
          clearMessage={clearMessage}
        />
      </form>
    </section>
  );
}

function Activity({ activity, index, planId, onSave, onOpenSource, initiallyOpen, jumpNonce }) {
  const [editing, setEditing] = useState(false);
  const [description, setDescription] = useState(activity.description || "");
  const [minutes, setMinutes] = useState(activity.minutes);
  const [teacherAction, setTeacherAction] = useState(activity.teacher_action || "");
  const [studentAction, setStudentAction] = useState(activity.student_action || "");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null);
  const detailsRef = useRef(null);
  const editRef = useRef(null);
  const textRef = useRef(null);

  useEffect(() => {
    setDescription(activity.description || "");
    setMinutes(activity.minutes);
    setTeacherAction(activity.teacher_action || "");
    setStudentAction(activity.student_action || "");
  }, [activity]);

  useEffect(() => {
    if (initiallyOpen && detailsRef.current) {
      detailsRef.current.open = true;
      detailsRef.current.querySelector("summary")?.focus({ preventScroll: true });
      if (jumpNonce) {
        detailsRef.current.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    }
  }, [initiallyOpen, jumpNonce]);

  useEffect(() => {
    if (editing) textRef.current?.focus();
  }, [editing]);

  async function submit(event) {
    event.preventDefault();
    const text = description.trim();
    if (!text) {
      setMessage({ text: "Nhập nội dung hoạt động trước khi lưu.", error: true });
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      const payload = {
        description: text,
        minutes: Number(minutes),
        ...(teacherAction.trim() ? { teacher_action: teacherAction.trim() } : {}),
        ...(studentAction.trim() ? { student_action: studentAction.trim() } : {}),
      };
      const updated = await api(`/api/plans/${planId}/activities/${activity.id}`, "PATCH", payload);
      setEditing(false);
      onSave(updated, activity.id);
    } catch (error) {
      setMessage({ text: error.message, error: true });
    } finally {
      setSaving(false);
    }
  }

  return (
    <details className="activity" ref={detailsRef} data-check-anchor={`activity-${activity.id}`}>
      <summary>
        <span className="step" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
        <span>
          <span className="activity-phase">{activity.phase}</span>
          <span className="activity-title"><MathText text={activity.title} /></span>
        </span>
        <span className="minutes">{activity.minutes} phút</span>
      </summary>
      <div className="activity-body">
        <p><MathText text={activity.description} /></p>
        {(activity.teacher_action || activity.student_action || activity.expected_product) && (
          <div className="activity-grid">
            {activity.teacher_action && (
              <div><strong>Hoạt động GV:</strong> <MathText text={activity.teacher_action} /></div>
            )}
            {activity.student_action && (
              <div><strong>Hoạt động HS:</strong> <MathText text={activity.student_action} /></div>
            )}
            {activity.expected_product && (
              <div><strong>Sản phẩm dự kiến:</strong> <MathText text={activity.expected_product} /></div>
            )}
          </div>
        )}
        {activity.source_chunk_ids?.length > 0 && (
          <div className="source-chips">
            <span className="chip-caption">Nguồn SGK:</span>
            {activity.source_chunk_ids.map((cid) => (
              <button key={cid} type="button" className="source-chip" onClick={() => onOpenSource(cid)}>
                {cid}
              </button>
            ))}
          </div>
        )}
        <button type="button" className="secondary-button" ref={editRef} hidden={editing} onClick={() => setEditing(true)}>
          Chỉnh hoạt động
        </button>
        {editing && (
          <form className="edit-form" onSubmit={submit}>
            <label htmlFor={`edit-${activity.id}`}>Mô tả hoạt động</label>
            <textarea id={`edit-${activity.id}`} ref={textRef} value={description} onChange={(event) => setDescription(event.target.value)} maxLength={900} rows={3} required />
            <LiveMathPreview text={description} alwaysShow />
            <div className="two-fields compact-top">
              <NumberField id={`min-${activity.id}`} name="minutes" label="Thời lượng" unit="phút" min={1} max={90} value={minutes} onChange={(e) => setMinutes(e.target.valueAsNumber || 1)} />
              <div>
                <label htmlFor={`gv-${activity.id}`}>Hoạt động GV</label>
                <input id={`gv-${activity.id}`} value={teacherAction} onChange={(e) => setTeacherAction(e.target.value)} placeholder="Hành động điều phối của giáo viên" />
                <LiveMathPreview text={teacherAction} />
              </div>
            </div>
            <label htmlFor={`hs-${activity.id}`}>Hoạt động HS</label>
            <input id={`hs-${activity.id}`} value={studentAction} onChange={(e) => setStudentAction(e.target.value)} placeholder="Nhiệm vụ học sinh thực hiện" />
            <LiveMathPreview text={studentAction} />
            <div className="edit-actions">
              <button type="submit" className="primary" disabled={saving}>Lưu phiên bản</button>
              <button type="button" className="secondary-button" disabled={saving} onClick={() => {
                setEditing(false);
                setMessage(null);
                setDescription(activity.description || "");
                setMinutes(activity.minutes);
                setTeacherAction(activity.teacher_action || "");
                setStudentAction(activity.student_action || "");
                requestAnimationFrame(() => editRef.current?.focus());
              }}>Hủy</button>
            </div>
            <Feedback message={message} />
          </form>
        )}
      </div>
    </details>
  );
}

const WHOLE_PLAN = "whole-plan";
const EXIT_TICKET = "exit-ticket";
const EDIT_IDEAS = {
  exit: ["Câu 1: đổi sang câu dễ hơn", "Viết lời giải thích rõ hơn cho đáp án", "Đổi số liệu cả 3 câu"],
  activity: ["Viết sản phẩm chi tiết hơn", "Thêm một ví dụ thực tế", "Hướng dẫn giáo viên từng bước rõ hơn", "Rút ngắn 2 phút"],
  tiers: ["Mức A: thêm một gợi ý", "Mức B: thêm một câu vận dụng", "Mức C: thêm bài toán thực tế", "Viết sản phẩm chi tiết hơn"],
  whole: ["Thêm nhiều hoạt động nhóm", "Dùng ví dụ gần với đời sống", "Giải thích lí thuyết kĩ hơn"],
};

// "sửa các lỗi trên cho tôi đi" names no part and no change: it means everything the check has flagged.
const FIX_ALL_WORDS = new Set((
  "ban ai hay giup minh toi em thay co cho voi di nhe nha a oi lam on sua chua khac phuc giai lai dung het tat ca toan bo cac nhung moi "
  + "may hai ba bon nam loi sai cau dap an diem phan vi tri tren nay do kia dang bi bao duoc ghi chu con luon ngay can phai va"
).split(" "));

function asksToFixAll(text) {
  const words = text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/đ/g, "d").match(/[a-z]+|\d+/g) || [];
  return words.some((word) => /^(?:sua|chua|khac)$/.test(word))
    && /\b(?:loi|sai|het|tat ca|toan bo|cho (?:nay|tren|do|dang|can))\b/.test(words.join(" "))
    && words.every((word) => FIX_ALL_WORDS.has(word) || /^\d$/.test(word));
}

function fixAllLabel(spots) {
  return spots.length > 1 ? `✧ Nhờ AI sửa hết ${spots.length} chỗ` : "✧ Nhờ AI sửa chỗ này";
}

function placeNames(spots) {
  return spots.map((spot) => `“${spot.place}”`).join(", ");
}

// What the AI is told about one flagged place: exactly what the teacher reads there.
function flaggedPlace(spot, isSecondTry) {
  const found = spot.aiResult ? ` AI giải lại ra: ${spot.aiResult}.` : "";
  return {
    place: spot.id,
    note: `${spot.place}: ${spot.reasons.join(" ")}${found}`.slice(0, 3000),
    recheck_only: Boolean(spot.recheckOnly),
    second_try: isSecondTry,
  };
}

function ChatEditBar({ plan, onPlanUpdated, request, spots, versions, ignoredKeys }) {
  const [text, setText] = useState("");
  const [chosenTarget, setChosenTarget] = useState("");
  const [submitting, setSubmitting] = useState(null);
  const [feedback, setFeedback] = useState(null);
  const [pendingReplan, setPendingReplan] = useState(null);
  const [undoId, setUndoId] = useState(null);
  const inputRef = useRef(null);

  // "hoạt động 3" in the text selects that activity until the teacher picks one.
  const typedNumber = Number(/(?:hoạt động|hđ)\s*(?:số\s*)?(\d+)(?!\d|\s*phút)/i.exec(text.normalize("NFC"))?.[1]);
  const hasExitTicket = plan.exit_ticket?.length > 0;
  const isKnown = chosenTarget === WHOLE_PLAN || (chosenTarget === EXIT_TICKET && hasExitTicket)
    || plan.activities.some((act) => act.id === chosenTarget);
  const typedTarget = hasExitTicket && /cuối giờ|\bET\s?\d/i.test(text.normalize("NFC")) ? EXIT_TICKET : plan.activities[typedNumber - 1]?.id;
  const target = isKnown ? chosenTarget : typedTarget || "";
  const fixable = spots.filter((spot) => spot.canAskAi);
  const targetActivity = plan.activities.find((act) => act.id === target);
  const submitLabel = target === WHOLE_PLAN
    ? "Soạn lại cả giáo án"
    : target === EXIT_TICKET
      ? "Sửa câu cuối giờ"
      : targetActivity ? `Sửa hoạt động ${plan.activities.indexOf(targetActivity) + 1}` : "Nhờ AI sửa";
  const ideas = target === WHOLE_PLAN ? EDIT_IDEAS.whole : target === EXIT_TICKET ? EDIT_IDEAS.exit : targetActivity?.tiers?.length > 0 ? EDIT_IDEAS.tiers : EDIT_IDEAS.activity;

  useEffect(() => {
    if (!request) return;
    inputRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    if (submitting) return;
    setPendingReplan(null);
    if (request.spots) {
      // The notes already say what to change, so the teacher does not have to write anything.
      fixSpots(request.spots);
      return;
    }
    setChosenTarget(request.activityId);
    setText(request.text);
    setFeedback(null);
    inputRef.current?.focus({ preventScroll: true });
  }, [request]);

  // An undo offer belongs to the plan the AI has just written.
  useEffect(() => {
    setUndoId((current) => (current && current.after === plan.id ? current : null));
  }, [plan.id]);

  function pick(id) {
    setChosenTarget(id);
    setPendingReplan(null);
    setFeedback(null);
  }

  async function fixSpots(asked) {
    const isAsked = (spot) => asked.some((item) => item.id === spot.id);
    let [current, history, left, extra, problem] = [plan, versions, asked, [], ""];
    setFeedback(null);
    setUndoId(null);
    try {
      // What is still wrong after the first correction gets one more, so the teacher only has to click once.
      for (let round = 0; round < 2; round += 1) {
        const todo = round === 0 ? asked : left.filter((spot) => spot.level === "fix" && spot.canAskAi);
        if (todo.length === 0) break;
        setSubmitting(round === 0 ? "fix" : "fix-again");
        const result = await api(`/api/plans/${current.id}/fix-flagged`, "POST", {
          places: todo.map((spot) => flaggedPlace(spot, round > 0 && !asked.find((item) => item.id === spot.id).recheckOnly)),
        });
        if (!result.plan) {
          problem = result.message;
          break;
        }
        current = result.plan;
        history = [result.snapshot, ...history];
        const after = buildChecks(current, result.snapshot, history, ignoredKeys).spots;
        left = after.filter(isAsked);
        extra = after.filter((spot) => !isAsked(spot) && !spots.some((item) => item.id === spot.id));
      }
    } catch (error) {
      problem = error.message;
    }
    setSubmitting(null);
    if (current === plan) {
      setFeedback({ text: problem, error: true });
      return;
    }
    setText("");
    setChosenTarget("");
    setUndoId({ before: plan.id, after: current.id });
    onPlanUpdated(current, (left[0] || asked[0]).id);
    const done = asked.length - left.length;
    const outcome = left.length === 0
      ? `Đã xong ${asked.length > 1 ? `cả ${asked.length} chỗ` : placeNames(asked)}. AI kiểm tra lại không còn báo lỗi ở đó.`
      : `${done > 0 ? `Đã xong ${done}/${asked.length} chỗ. ` : ""}${placeNames(left)} vẫn cần bạn xem: đọc ghi chú ở đó rồi bấm “Sửa”.`;
    const isUnchecked = left.length > 0 && left.every((spot) => spot.recheckOnly) && !asked.every((spot) => spot.recheckOnly);
    const news = extra.length > 0 ? ` Lần kiểm tra này báo thêm ${placeNames(extra)}.` : "";
    setFeedback({
      text: (isUnchecked
        ? `Đã sửa ${asked.length > 1 ? `${asked.length} chỗ` : placeNames(asked)}, nhưng AI chưa giải lại được${asked.length > 1 ? ` ${placeNames(left)}` : ""} để kiểm tra, thường là vì hết lượt gọi. Bạn giải nhanh lại, hoặc bấm “Nhờ AI kiểm tra” sau.`
        : outcome) + news,
      error: left.length > 0,
    });
  }

  async function runEdit(confirmReplan = false) {
    const trimmed = (confirmReplan ? pendingReplan?.text : text)?.trim();
    if (!trimmed) return;
    if (!confirmReplan && target !== WHOLE_PLAN && asksToFixAll(trimmed)) {
      if (fixable.length > 0) fixSpots(fixable);
      else setFeedback({ text: "Phần kiểm tra không báo chỗ nào AI sửa được. Bạn viết rõ muốn đổi gì.", error: true });
      return;
    }
    setSubmitting(confirmReplan ? "whole" : "part");
    setFeedback(null);
    setUndoId(null);
    try {
      const whole = target === WHOLE_PLAN || confirmReplan;
      const part = target === EXIT_TICKET ? { exit_ticket: true } : { activity_id: target || null };
      const result = await api(`/api/plans/${plan.id}/chat-edit`, "POST", {
        text: trimmed,
        ...(whole ? { whole_plan: true } : part),
        confirm_replan: confirmReplan,
      });
      if (result.requires_confirmation) {
        setPendingReplan({ text: trimmed, message: result.message });
        return;
      }
      setPendingReplan(null);
      if (result.plan) {
        setText("");
        setChosenTarget("");
        setUndoId({ before: plan.id, after: result.plan.id });
        const changed = !whole && target === EXIT_TICKET ? `exit-${plan.exit_ticket[0].id}` : result.activity_id && `activity-${result.activity_id}`;
        onPlanUpdated(result.plan, changed);
      }
      setFeedback({ text: result.message, error: result.action === "clarify" });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setSubmitting(null);
    }
  }

  async function undo() {
    setSubmitting("undo");
    try {
      const restored = await api(`/api/plans/${undoId.before}/rollback`, "POST");
      setUndoId(null);
      onPlanUpdated(restored.plan, null);
      setFeedback({ text: "Đã quay lại bản trước khi sửa." });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setSubmitting(null);
    }
  }

  return (
    <div className="chat-edit-box">
      <div className="chat-edit-head">
        <strong>Nhờ AI sửa giáo án</strong>
        <p>AI chỉ viết lại phần bạn chọn, các phần khác giữ nguyên.</p>
      </div>
      {fixable.length > 0 && !submitting && (
        <div className="fix-all">
          <button type="button" className="primary" onClick={() => fixSpots(fixable)}>{fixAllLabel(fixable)}</button>
          <span>{fixable.map((spot) => spot.place).join(", ")}</span>
        </div>
      )}
      <div className="edit-target" role="group" aria-label="Sửa phần nào?">
        <span>Sửa phần nào?</span>
        {plan.activities.map((act, idx) => (
          <button key={act.id} type="button" className="preset-pill" aria-pressed={target === act.id} disabled={Boolean(submitting)} onClick={() => pick(act.id)}>
            {idx + 1}. {phaseDisplayTitle(act.phase)}{act.tiers?.length > 0 ? " và phiếu bài tập" : ""}
          </button>
        ))}
        {hasExitTicket && (
          <button type="button" className="preset-pill" aria-pressed={target === EXIT_TICKET} disabled={Boolean(submitting)} onClick={() => pick(EXIT_TICKET)}>
            Câu kiểm tra cuối giờ
          </button>
        )}
        <button type="button" className="preset-pill" aria-pressed={target === WHOLE_PLAN} disabled={Boolean(submitting)} onClick={() => pick(WHOLE_PLAN)}>
          Cả giáo án
        </button>
      </div>
      <label htmlFor="ai-edit-text">Đổi như thế nào?</label>
      <form
        className="question-form"
        onSubmit={(event) => {
          event.preventDefault();
          runEdit(false);
        }}
      >
        <input
          id="ai-edit-text"
          ref={inputRef}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Viết như nói với đồng nghiệp, ví dụ: thêm một ví dụ thực tế"
          maxLength={600}
          required
        />
        <button type="submit" className="primary" disabled={Boolean(submitting)}>
          {submitting && submitting !== "undo" ? "Đang sửa…" : submitLabel}
        </button>
      </form>
      <LiveMathPreview text={text} />
      {target && !submitting && !text.trim() && (
        <div className="suggestions edit-ideas" aria-label="Gợi ý">
          {ideas.map((idea) => (
            <button key={idea} type="button" onClick={() => { setText(idea); inputRef.current?.focus(); }}>{idea}</button>
          ))}
        </div>
      )}
      {submitting === "part" && <GenerationProgress stages={EDIT_STAGES} note={EDIT_NOTE} />}
      {submitting === "whole" && <GenerationProgress />}
      {submitting === "fix" && <GenerationProgress stages={FIX_STAGES} note={EDIT_NOTE} />}
      {submitting === "fix-again" && <GenerationProgress stages={FIX_AGAIN_STAGES} note={EDIT_NOTE} />}
      {pendingReplan && !submitting && (
        <div className="replan-confirm" role="alert">
          <p>{pendingReplan.message}</p>
          <div className="edit-actions">
            <button type="button" className="primary" onClick={() => runEdit(true)}>
              Soạn lại cả giáo án
            </button>
            <button type="button" className="secondary-button" onClick={() => setPendingReplan(null)}>
              Hủy
            </button>
          </div>
        </div>
      )}
      <div className="edit-result">
        <Feedback message={feedback} />
        {undoId && !submitting && <button type="button" className="secondary-button" onClick={undo}>Hoàn tác</button>}
      </div>
    </div>
  );
}

function ExportPreviewModal({ plan, badge, spotCount, initialEdition = "teacher", onClose }) {
  const [edition, setEdition] = useState(initialEdition);
  const [loading, setLoading] = useState(true);
  const isTeacher = edition === "teacher";
  const previewSrc = exportUrl(plan.id, "pdf", isTeacher, true);

  useEffect(() => {
    setEdition(initialEdition);
  }, [initialEdition, plan.id]);

  useEffect(() => {
    setLoading(true);
  }, [plan.id, edition]);

  useEffect(() => {
    function onKey(event) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const titleText = plan?.title ? String(plan.title).normalize("NFC") : "Giáo án";

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={`Xem trước bản in ${titleText}`}
      onClick={onClose}
    >
      <div className="modal-card export-preview-modal" onClick={(e) => e.stopPropagation()}>
        <header className="modal-header export-preview-header">
          <div>
            <div className="badge-row">
              <span className="version">
                {plan?.version ? `Phiên bản v${plan.version}` : "Giáo án mẫu"}
              </span>
              {badge && <span className={`status-badge status-${plan.review_status.toLowerCase()}`}>{badge}</span>}
            </div>
            <h3>
              Xem trước bản in &amp; Tải về — <MathText text={titleText} />
            </h3>
          </div>
          <button type="button" className="secondary-button" onClick={onClose}>
            Đóng ✕
          </button>
        </header>

        <div className="export-preview-toolbar">
          <div className="edition-switch" role="tablist" aria-label="Chọn phiên bản xem trước">
            <button
              type="button"
              role="tab"
              aria-selected={isTeacher}
              className={`edition-tab${isTeacher ? " active" : ""}`}
              onClick={() => setEdition("teacher")}
            >
              <strong>Bản Giáo viên</strong>
              <small>có đáp án &amp; đồ thị</small>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={!isTeacher}
              className={`edition-tab${!isTeacher ? " active" : ""}`}
              onClick={() => setEdition("student")}
            >
              <strong>Phiếu Học sinh</strong>
              <small>không đáp án</small>
            </button>
          </div>

          <div className="export-preview-actions">
            <a className="download primary-download" href={exportUrl(plan.id, "docx", isTeacher)}>
              <span aria-hidden="true">↓</span> {isTeacher ? "Tải DOCX Giáo viên" : "Tải DOCX Phiếu HS"}
            </a>
            <a className="download" href={exportUrl(plan.id, "pdf", isTeacher)}>
              <span aria-hidden="true">↓</span> {isTeacher ? "Tải PDF GV" : "Tải PDF HS"}
            </a>
            <a className="download" href={exportUrl(plan.id, "md", isTeacher)}>
              <span aria-hidden="true">↓</span> {isTeacher ? "Markdown" : "Markdown HS"}
            </a>
            <a className="download" href={previewSrc} target="_blank" rel="noreferrer">
              Mở tab mới <span aria-hidden="true">↗</span>
            </a>
          </div>
        </div>

        {!isTeacher ? (
          <p className="export-preview-note safe">
            Đang xem đúng Phiếu Học sinh — toàn bộ đáp án và đồ thị lời giải đã được ẩn tự động.
          </p>
        ) : spotCount > 0 ? (
          <p className="export-preview-note warn">
            Còn {spotCount} chỗ cần xem lại. Bạn nên đóng cửa sổ này và xem các chỗ đó trước khi tải về.
          </p>
        ) : null}

        <div className="export-preview-body">
          {loading && (
            <div className="export-preview-loading" role="status" aria-live="polite">
              Đang dựng bản xem trước PDF…
            </div>
          )}
          <iframe
            key={`${plan.id}-${edition}`}
            className="export-preview-frame"
            title={isTeacher ? `Xem trước PDF Bản Giáo viên — ${titleText}` : `Xem trước PDF Phiếu Học sinh — ${titleText}`}
            src={previewSrc}
            onLoad={() => setLoading(false)}
          />
        </div>
      </div>
    </div>
  );
}

// Notices about the whole plan, as opposed to findings at one place.
const PLAN_NOTICE_RE = /^(?:Bản khung offline|Đang dùng mục tiêu tạm)/;

const IGNORED_STORAGE_KEY = "soan-toan-ignored-checks";
function readIgnoredKeys() {
  try {
    const keys = JSON.parse(localStorage.getItem(IGNORED_STORAGE_KEY));
    return Array.isArray(keys) ? keys : [];
  } catch {
    return [];
  }
}

function spotSummary({ fixCount, lookCount }) {
  const parts = [fixCount > 0 && `${fixCount} chỗ cần sửa`, lookCount > 0 && `${lookCount} chỗ nên xem lại`].filter(Boolean);
  return `Có ${parts.join(" và ")}.`;
}

function checkSummary(checks) {
  const { spots, confirmed, calculated, total, hasReview } = checks;
  if (spots.length > 0) return `${spotSummary(checks)}${hasReview ? "" : " AI chưa giải lại đáp án của bản này."}`;
  if (!hasReview) return "AI chưa kiểm tra bản này. Bạn tự giải lại các câu trong phiếu trước khi in.";
  if (checks.ignored.length > 0) return "Không còn chỗ nào cần xem.";
  if (confirmed < total) return "Không thấy chỗ nào sai.";
  return calculated > 0
    ? `Không thấy chỗ nào sai. AI đã giải lại cả ${total} câu và đều khớp đáp án.`
    : `Không thấy chỗ nào sai. AI đã giải lại cả ${total} câu và đều khớp, nhưng máy chưa tính lại được câu nào. Bạn giải nhanh các câu có tính toán cho chắc.`;
}

function CheckResults({ checks, loading, telemetry, onJump, onRestore }) {
  const { snapshot, runLog, versions } = telemetry;
  const review = snapshot?.review;
  const issues = [...(snapshot?.hard_issues || []), ...(review?.issues || [])];
  const tone = !checks?.hasReview || checks.lookCount > 0 ? "look" : "ok";
  return (
    <section id="check-section" className="check-section" aria-labelledby="check-heading">
      <h3 id="check-heading">Kết quả kiểm tra</h3>
      {!checks ? (
        <p className="muted-note">{loading ? "Đang tải kết quả kiểm tra…" : "Chưa có kết quả kiểm tra cho giáo án này."}</p>
      ) : (
        <>
          <p className={`check-summary ${checks.fixCount > 0 ? "fix" : tone}`}>{checkSummary(checks)}</p>
          {checks.spots.length > 0 && (
            <ul className="check-list">
              {checks.spots.map((spot) => (
                <li key={spot.id} className={spot.level}>
                  <div>
                    <p><span className="check-tag">{spot.level === "fix" ? "Cần sửa" : "Nên xem lại"}</span> <strong>{spot.place}</strong></p>
                    {spot.reasons.map((reason) => <p key={reason}><MathText text={reason} /></p>)}
                  </div>
                  <button type="button" onClick={() => onJump(spot.id)} aria-label={`Tới ${spot.place}`}>Tới chỗ này</button>
                </li>
              ))}
            </ul>
          )}
          {checks.ignored.length > 0 && (
            <p className="muted-note">
              Bạn đã chọn không sửa: {checks.ignored.map((spot) => spot.place).join(", ")}.{" "}
              <button type="button" className="check-restore" onClick={() => onRestore(checks.ignored.map((spot) => spot.key))}>Hiện lại</button>
            </p>
          )}
          {checks.passed.length > 0 && (
            <details className="tech-details">
              <summary>Đã kiểm tra và không thấy lỗi: {checks.passed.length} câu</summary>
              <ul className="check-passed">
                {checks.passed.map((item) => (
                  <li key={item.anchor}>
                    <button type="button" onClick={() => onJump(item.anchor)}>{item.place}</button>
                    <span>{item.how}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
          <details className="tech-details">
            <summary>Nhận xét thêm và thông số kỹ thuật</summary>
            <div className="tech-details-body">
              {checks.notes.length > 0 && (
                <ul className="check-notes">
                  {checks.notes.map((note) => <li key={note.place + note.text}><strong>{note.place}:</strong> <MathText text={note.text} /></li>)}
                </ul>
              )}
              {Object.keys(review?.perspective_notes || {}).length > 0 && (
                <div className="perspective-grid">
                  {Object.entries(review.perspective_notes).map(([roleKey, note]) => (
                    <article key={roleKey} className="audit-card">
                      <strong>{perspectiveLabels[roleKey] || roleKey}</strong>
                      <p><MathText text={note} /></p>
                    </article>
                  ))}
                </div>
              )}
              <p className="muted-note">
                {[
                  review && `Điểm AI chấm: ${Math.round(review.quality_score)}/100`,
                  versions.length > 1 && `${versions.length} phiên bản`,
                  runLog?.model && `Mô hình: ${runLog.model}`,
                  runLog?.token_usage?.total_tokens && `${runLog.token_usage.total_tokens} token`,
                  runLog?.latency_ms && `${(runLog.latency_ms / 1000).toFixed(1)} giây`,
                ].filter(Boolean).join(" · ")}
              </p>
              {issues.length > 0 && (
                <ul className="issue-list">
                  {issues.map((issue, idx) => (
                    <li key={`${issue.code}-${idx}`} className="issue-row">
                      <div className="math-head">
                        <span className={`severity-pill severity-${issue.severity}`}>{severityLabels[issue.severity] || issue.severity}</span>
                        <strong>{issue.code}</strong>
                        {issue.field_path && <small>{issue.field_path}</small>}
                      </div>
                      <p><MathText text={issue.evidence} /></p>
                      {issue.suggestion && <p className="issue-suggest">Gợi ý: <MathText text={issue.suggestion} /></p>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </details>
        </>
      )}
    </section>
  );
}

function Preview({ plan, lesson, focusAnchor, generating, telemetry, onSave, onChatUpdated, loadError, previewRef, onOpenSource }) {
  const [exportPreviewEdition, setExportPreviewEdition] = useState(null);
  const [docEdition, setDocEdition] = useState("teacher");
  const [activeEditRequest, setActiveEditRequest] = useState(null);
  const [showSample, setShowSample] = useState(false);
  const [aiRequest, setAiRequest] = useState(null);

  useEffect(() => {
    setDocEdition("teacher");
  }, [plan?.id]);

  function jumpToSpot(id) {
    setDocEdition("teacher");
    setActiveEditRequest({ anchor: id, nonce: Date.now() });
  }

  function scrollToSection(id) {
    const root = previewRef?.current;
    if (!root) return;
    const el = root.querySelector(`#${id}`);
    if (!el) return;
    if (el.tagName === "DETAILS") el.open = true;
    if (id.startsWith("docx-sec-")) {
      const stage = root.querySelector(".docx-stage");
      if (stage) {
        const top = stage.scrollTop + (el.getBoundingClientRect().top - stage.getBoundingClientRect().top) - 14;
        stage.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
        return;
      }
    }
    el.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  const allSources = useMemo(() => {
    if (!plan) return [];
    const seen = new Set();
    const out = [];
    const add = (ids) => {
      for (const id of ids || []) {
        if (id && !seen.has(id)) {
          seen.add(id);
          out.push(id);
        }
      }
    };
    add(plan.source_chunk_ids);
    for (const act of plan.activities || []) {
      add(act.source_chunk_ids);
      for (const t of act.tiers || []) add(t.source_chunk_ids);
    }
    for (const item of plan.exit_ticket || []) add(item.source_chunk_ids);
    return out;
  }, [plan]);

  const [bloomInfo, setBloomInfo] = useState(null);
  const [student, setStudent] = useState({});
  const planId = plan?.id;
  useEffect(() => {
    setBloomInfo(null);
    setStudent({});
    if (!planId) return undefined;
    let active = true;
    api(`/api/plans/${encodeURIComponent(planId)}/bloom`)
      .then((data) => active && setBloomInfo(data))
      .catch((error) => active && setBloomInfo({ note: error.message }));
    api(`/api/plans/${encodeURIComponent(planId)}/student`)
      .then((data) => active && setStudent({ plan: data }))
      .catch((error) => active && setStudent({ error: error.message }));
    return () => {
      active = false;
    };
  }, [planId]);

  const isSample = plan?.id === "sample";
  const isLoadingChecks = !isSample && telemetry.planId !== planId;
  const { snapshot, versions } = telemetry;
  const [ignoredKeys, setIgnoredKeys] = useState(readIgnoredKeys);
  function updateIgnored(change) {
    const next = change(ignoredKeys).slice(-200);
    setIgnoredKeys(next);
    try {
      localStorage.setItem(IGNORED_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Private windows may refuse storage; the choice then lasts until the page is closed.
    }
  }
  const checks = useMemo(
    () => (plan && !isSample && !isLoadingChecks && snapshot ? buildChecks(plan, snapshot, versions, ignoredKeys) : null),
    [plan, isSample, isLoadingChecks, snapshot, versions, ignoredKeys],
  );
  const spots = checks?.spots || [];
  const fixable = spots.filter((spot) => spot.canAskAi);
  const planNotices = (plan?.warnings || []).filter((text) => PLAN_NOTICE_RE.test(text));

  const isTeacherEdition = docEdition === "teacher";
  const badge = isSample
    ? "Bản mẫu"
    : checks?.ignored.length > 0
      ? "Đã xem các ghi chú"
      : checks?.hasReview && plan.review_status === "NEEDS_REVIEW"
      ? "Không thấy lỗi, nên đọc lại"
      : statusLabels[plan?.review_status] || plan?.review_status;
  const lessonPlace = lesson
    ? `Tập ${lesson.volume} · Chương ${lesson.chapter}${lesson.lesson_id.endsWith("_REV") ? "" : ` · Bài ${lesson.lesson_order}`}`
    : plan?.source;

  if (isSample && !showSample) {
    return (
      <section className="card preview welcome-card" aria-labelledby="preview-title" ref={previewRef}>
        <Parabola />
        <div className="welcome-copy">
          <h2 id="preview-title">{generating ? "Đang soạn giáo án của bạn" : "Soạn giáo án phân hóa Toán 10"}</h2>
          {generating ? (
            <p>Giáo án sẽ hiện ở đây khi soạn xong và đã qua bước kiểm tra đáp án.</p>
          ) : (
            <>
              <ol>
                <li>Chọn bài dạy và thời lượng ở cột bên trái.</li>
                <li>Cho biết sĩ số và sức học của lớp.</li>
                <li>Bấm <strong>Tạo giáo án</strong>. Bạn nhận được giáo án cho giáo viên và phiếu bài tập 3 mức cho học sinh.</li>
              </ol>
              <button type="button" className="secondary-button" onClick={() => setShowSample(true)}>Xem một bản mẫu</button>
            </>
          )}
        </div>
      </section>
    );
  }

  return (
    <section className="card preview docx-preview-card" aria-labelledby="preview-title" ref={previewRef}>
      <header className="preview-header docx-header">
        <div className="preview-top">
          <div className="preview-heading">
            <h2 id="preview-title">{plan?.title ? <MathText text={String(plan.title).normalize("NFC")} /> : "Giáo án"}</h2>
            {plan && (
              <p>
                {lessonPlace} · {plan.profile.duration_min} phút · {plan.profile.class_size} học sinh
                {isSample ? "" : ` · Phiên bản ${plan.version}`}
              </p>
            )}
            {!plan && <p>{loadError || "Đang tải…"}</p>}
          </div>
          {plan && !isLoadingChecks && spots.length === 0 && (
            <span className={`status-badge status-${isSample ? "draft" : plan.review_status.toLowerCase()}`}>{badge}</span>
          )}
        </div>
        {plan && (
          <div className="export-group">
            <div className="mini-edition-switch" role="tablist" aria-label="Chọn bản đang xem">
              <button
                type="button"
                role="tab"
                aria-selected={isTeacherEdition}
                className={isTeacherEdition ? "active" : ""}
                onClick={() => setDocEdition("teacher")}
              >
                Giáo án
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={!isTeacherEdition}
                className={!isTeacherEdition ? "active" : ""}
                onClick={() => setDocEdition("student")}
              >
                Phiếu học sinh
              </button>
            </div>
            <a className="download export-first" href={exportUrl(plan.id, "docx", isTeacherEdition)}>Tải Word</a>
            <button
              type="button"
              className="download primary-download"
              onClick={() => setExportPreviewEdition(docEdition)}
            >
              Xem bản in PDF
            </button>
          </div>
        )}
        {spots.length + planNotices.length > 0 && (
          <div className="warning-banner" role="alert">
            {planNotices.map((text) => <p key={text}>{text}</p>)}
            {spots.length > 0 && (
              <>
                <strong>{spotSummary(checks)} Bấm vào để tới đúng chỗ:</strong>
                <div className="spot-links">
                  {spots.map((spot) => (
                    <button key={spot.id} type="button" className={spot.level} onClick={() => jumpToSpot(spot.id)}>
                      {spot.place}
                    </button>
                  ))}
                  {fixable.length > 0 && (
                    <button type="button" className="ask-ai" onClick={() => setAiRequest({ spots: fixable })}>{fixAllLabel(fixable)}</button>
                  )}
                </div>
              </>
            )}
          </div>
        )}
      </header>

      {plan && (
        <nav className="docx-nav" aria-label="Chuyển nhanh trong giáo án">
          {isTeacherEdition && (
            <>
              <button type="button" onClick={() => scrollToSection("docx-sec-objectives")}>Mục tiêu</button>
              <button type="button" onClick={() => scrollToSection("docx-sec-activities")}>Tiến trình</button>
              <button type="button" onClick={() => scrollToSection("docx-sec-worksheets")}>Phiếu bài tập</button>
              <button type="button" onClick={() => scrollToSection("docx-sec-answers")}>Đáp án</button>
              <button type="button" onClick={() => scrollToSection("docx-sec-pivot")}>Phương án ứng biến</button>
            </>
          )}
          {!isSample && (
            <button
              type="button"
              className={`docx-nav-audit${spots.length > 0 ? " has-alert" : ""}`}
              onClick={() => scrollToSection("check-section")}
            >
              Kết quả kiểm tra{spots.length > 0 ? ` (${spots.length})` : ""}
            </button>
          )}
        </nav>
      )}

      {plan && !isTeacherEdition && !student.plan && (
        <p className="muted-note">{student.error || "Đang mở phiếu học sinh…"}</p>
      )}
      {plan && (isTeacherEdition || student.plan) && (
        <DocxEditorView
          plan={isTeacherEdition ? plan : student.plan}
          lesson={lesson}
          bloomInfo={bloomInfo}
          docEdition={docEdition}
          tierMeta={tierMeta}
          bloomMeta={bloomMeta}
          resolveTaskBloom={resolveTaskBloom}
          allSources={allSources}
          onSavePlan={(updated) => onSave(updated, null)}
          onOpenSource={onOpenSource}
          onAskAi={(activityId, text) => setAiRequest({ activityId, text })}
          onFixSpot={(spot) => setAiRequest({ spots: [spot] })}
          checkSpots={spots}
          onIgnoreSpot={(key) => updateIgnored((keys) => [...keys, key])}
          focusAnchor={focusAnchor}
          activeEditRequest={activeEditRequest}
        />
      )}

      {plan && !isSample && (
        <div className="docx-chat-wrap">
          <ChatEditBar plan={plan} onPlanUpdated={onChatUpdated} request={aiRequest} spots={spots} versions={versions} ignoredKeys={ignoredKeys} />
        </div>
      )}

      {plan && !isSample && (
        <CheckResults checks={checks} loading={isLoadingChecks} telemetry={telemetry} onJump={jumpToSpot} onRestore={(shown) => updateIgnored((keys) => keys.filter((key) => !shown.includes(key)))} />
      )}

      {plan && exportPreviewEdition && (
        <ExportPreviewModal
          plan={plan}
          badge={isLoadingChecks || spots.length > 0 ? null : badge}
          spotCount={spots.length}
          initialEdition={exportPreviewEdition}
          onClose={() => setExportPreviewEdition(null)}
        />
      )}
    </section>
  );
}

const NO_TELEMETRY = { planId: null, snapshot: null, versions: [], runLog: null };

export default function Workspace({
  visible,
  syllabus,
  selectedLessonId,
  setSelectedLessonId,
  plan,
  setPlan,
  profile,
  setProfile,
  tab,
  setTab,
  loading,
  loadError,
  onConnected,
  onOpenSource,
}) {
  const [generating, setGenerating] = useState(false);
  const [message, setMessage] = useState(null);
  const [edited, setEdited] = useState(null);
  const [selectedObjectives, setSelectedObjectives] = useState([]);
  const [naturalRequest, setNaturalRequest] = useState("");
  const [telemetry, setTelemetry] = useState(NO_TELEMETRY);
  const wantedPlanId = useRef(null);
  const previewRef = useRef(null);

  useEffect(() => {
    const found = syllabus.find((item) => item.lesson_id === selectedLessonId);
    if (found) {
      setSelectedObjectives(found.objectives.map((o) => o.text));
    }
  }, [syllabus, selectedLessonId]);

  async function refreshTelemetry(targetPlanId) {
    wantedPlanId.current = targetPlanId;
    if (!targetPlanId || targetPlanId === "sample") {
      setTelemetry(NO_TELEMETRY);
      return null;
    }
    const [versionsRes, logsRes] = await Promise.allSettled([
      api(`/api/plans/${encodeURIComponent(targetPlanId)}/versions`),
      api(`/api/sessions/run-logs?plan_id=${encodeURIComponent(targetPlanId)}`),
    ]);
    const versions = Array.isArray(versionsRes.value) ? versionsRes.value : [];
    const snapshot = versions.find((item) => item?.plan?.id === targetPlanId) || null;
    // Another plan may have been opened while this one was loading.
    if (wantedPlanId.current === targetPlanId) {
      setTelemetry({
        planId: targetPlanId, snapshot, versions, runLog: (Array.isArray(logsRes.value) && logsRes.value[0]) || null,
      });
    }
    return snapshot;
  }

  useEffect(() => {
    refreshTelemetry(plan?.id);
  }, [plan?.id]);

  async function generate(event) {
    event.preventDefault();
    const sum = groups.reduce((total, [, key]) => total + Number(profile[key]), 0);
    if (sum !== 100) {
      const supportInput = event.currentTarget.elements.support_pct;
      supportInput?.closest("details")?.setAttribute("open", "");
      supportInput?.focus();
      setMessage({ text: "Tổng tỷ lệ ba nhóm học sinh phải bằng 100%.", error: true });
      return;
    }
    const startedAt = Date.now();
    setGenerating(true);
    setMessage(null);
    try {
      const payload = {
        ...profile,
        lesson_id: selectedLessonId,
        objectives: selectedObjectives.length > 0 ? selectedObjectives : undefined,
        natural_request: naturalRequest.trim() || undefined,
      };
      const saved = await api("/api/plans", "POST", payload);
      setTab("activities");
      setPlan(saved);
      const snapshot = await refreshTelemetry(saved.id);
      const took = formatDuration(Math.round((Date.now() - startedAt) / 1000));
      setMessage(snapshot?.review
        ? { text: `Đã tạo xong giáo án sau ${took}.` }
        // A review only exists when the whole pipeline ran.
        : { text: `Đã tạo giáo án sau ${took}, nhưng AI chưa kiểm tra xong đáp án. Hãy soát kỹ hoặc tạo lại.`, error: true });
      onConnected();
      if (window.matchMedia("(max-width: 700px)").matches) {
        previewRef.current?.scrollIntoView({ block: "start" });
      }
    } catch (error) {
      setMessage({ text: error.message, error: true });
    } finally {
      setGenerating(false);
    }
  }

  function saveEdit(saved, anchor) {
    setEdited({ planId: saved.id, anchor });
    setPlan(saved);
    refreshTelemetry(saved.id);
    setMessage({ text: `Đã lưu phiên bản v${saved.version}.` });
  }

  function handleChatUpdated(saved, anchor) {
    setEdited({ planId: saved.id, anchor });
    setPlan(saved);
    refreshTelemetry(saved.id);
    setMessage(null);
  }

  const planLesson = syllabus.find((item) => item.lesson_id === plan?.lesson_id) || null;

  return (
    <section id="workspace" className="view" aria-labelledby="workspace-title" hidden={!visible}>
      <h1 id="workspace-title" className="sr-only">Soạn giáo án</h1>
      <div className="workspace">
        <Settings
          syllabus={syllabus}
          selectedLessonId={selectedLessonId}
          setSelectedLessonId={setSelectedLessonId}
          selectedObjectives={selectedObjectives}
          setSelectedObjectives={setSelectedObjectives}
          naturalRequest={naturalRequest}
          setNaturalRequest={setNaturalRequest}
          profile={profile}
          setProfile={setProfile}
          loading={loading}
          generating={generating}
          onGenerate={generate}
          message={message}
          clearMessage={() => setMessage(null)}
        />
        <Preview
          plan={plan}
          lesson={planLesson}
          generating={generating}
          telemetry={telemetry}
          tab={tab}
          setTab={setTab}
          onSave={saveEdit}
          onChatUpdated={handleChatUpdated}
          previewRef={previewRef}
          focusAnchor={edited?.planId === plan?.id ? edited?.anchor : null}
          loadError={loadError}
          onOpenSource={onOpenSource}
        />
      </div>
    </section>
  );
}
