import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import Parabola from "./Parabola";

const groups = [
  ["support", "support_pct", "Hỗ trợ"],
  ["standard", "standard_pct", "Tiêu chuẩn"],
  ["extension", "extension_pct", "Mở rộng"],
];
const previewTabs = { activities: "Tiến trình", objectives: "Mục tiêu", worksheet: "Phiếu học tập" };
const equipmentOptions = ["Bảng và máy chiếu", "Bảng lớp", "Phiếu học tập in sẵn"];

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

function Settings({ profile, setProfile, loading, generating, onGenerate, message, clearMessage }) {
  const ratio = groups.reduce((total, [, key]) => total + Number(profile[key]), 0);
  function change(event) {
    const { name, value, type, valueAsNumber } = event.target;
    setProfile((previous) => ({ ...previous, [name]: type === "number" && value !== "" ? valueAsNumber : value }));
    clearMessage();
  }
  return (
    <section className="card settings" aria-labelledby="settings-title">
      <div className="section-heading">
        <span className="heading-icon" aria-hidden="true">≡</span>
        <div><h2 id="settings-title">Thiết lập tiết học</h2><p>Chọn hồ sơ lớp để tạo bản nháp.</p></div>
      </div>
      <form id="plan-form" onSubmit={onGenerate}>
        <label htmlFor="lesson">Bài học</label>
        <input id="lesson" value="Bài 16 · Hàm số bậc hai" readOnly />
        <div className="two-fields">
          <NumberField id="duration" name="duration_min" label="Thời lượng" unit="phút" min={30} max={120} value={profile.duration_min} onChange={change} />
          <NumberField id="size" name="class_size" label="Sĩ số" unit="HS" min={1} max={100} value={profile.class_size} onChange={change} />
        </div>
        <fieldset className="distribution">
          <legend>Phân bố học sinh <output className={ratio !== 100 ? "invalid" : undefined}>{ratio}%</output></legend>
          <div className="distribution-bar" aria-hidden="true">
            {groups.map(([id, key]) => <span key={id} hidden={Number(profile[key]) <= 0} style={{ flexGrow: Math.min(100, Math.max(0, Number(profile[key]))) }} />)}
          </div>
          <div className="three-fields">
            {groups.map(([id, key, label]) => (
              <NumberField key={id} id={id} name={key} label={label} unit="%" min={0} max={100} value={profile[key]} onChange={change} indicator />
            ))}
          </div>
        </fieldset>
        <label htmlFor="equipment">Thiết bị</label>
        <select name="equipment" id="equipment" value={profile.equipment} onChange={change}>
          {equipmentOptions.map((option) => <option key={option}>{option}</option>)}
        </select>
        <label htmlFor="learning-gap">Kiến thức cần ôn <small>Không bắt buộc</small></label>
        <textarea id="learning-gap" name="learning_gap" rows={2} maxLength={350} value={profile.learning_gap}
          onChange={change} placeholder="Ví dụ: Đọc tọa độ điểm trên đồ thị" />
        <button className="primary generate" type="submit" disabled={loading || generating}>
          <span aria-hidden="true">✧</span>{generating ? "Đang tạo giáo án…" : "Tạo giáo án"}<span className="button-arrow" aria-hidden="true">→</span>
        </button>
        <Feedback message={message} />
      </form>
    </section>
  );
}

function Activity({ activity, index, planId, onSave, initiallyOpen }) {
  const [editing, setEditing] = useState(false);
  const [description, setDescription] = useState(activity.description);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null);
  const detailsRef = useRef(null);
  const editRef = useRef(null);
  const textRef = useRef(null);
  useEffect(() => {
    if (initiallyOpen) {
      detailsRef.current.open = true;
      detailsRef.current.querySelector("summary").focus({ preventScroll: true });
    }
  }, [initiallyOpen]);
  useEffect(() => {
    if (editing) textRef.current.focus();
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
      const updated = await api(`/api/plans/${planId}/activities/${activity.id}`, "PATCH", { description: text });
      onSave(updated, activity.id);
    } catch (error) {
      setMessage({ text: error.message, error: true });
    } finally {
      setSaving(false);
    }
  }
  return (
    <details className="activity" ref={detailsRef}>
      <summary>
        <span className="step" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
        <span>
          <span className="activity-phase">{activity.phase}</span>
          <span className="activity-title">{activity.title}</span>
        </span>
        <span className="minutes">{activity.minutes} phút</span>
      </summary>
      <div className="activity-body">
        <p>{activity.description}</p>
        <button type="button" className="secondary-button" ref={editRef} hidden={editing} onClick={() => setEditing(true)}>Chỉnh hoạt động</button>
        {editing && (
          <form className="edit-form" onSubmit={submit}>
            <label htmlFor={`edit-${activity.id}`}>Nội dung hoạt động</label>
            <textarea id={`edit-${activity.id}`} ref={textRef} value={description} onChange={(event) => setDescription(event.target.value)} maxLength={900} rows={3} required />
            <div className="edit-actions">
              <button type="submit" className="primary" disabled={saving}>Lưu phiên bản</button>
              <button type="button" className="secondary-button" disabled={saving} onClick={() => {
                setEditing(false);
                setMessage(null);
                setDescription(activity.description);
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

function Preview({ plan, tab, setTab, onSave, openActivity, loadError, previewRef }) {
  return (
    <section className="card preview" aria-labelledby="preview-title" ref={previewRef}>
      <header className="preview-header">
        <div className="preview-top">
          <span className="version">{plan?.version ? `Phiên bản ${plan.version}` : plan ? "Giáo án mẫu" : "Bài 16"}</span>
          {plan && <a className="download" href={`/api/plans/${plan.id}/markdown`}><span aria-hidden="true">↓</span> Tải Markdown</a>}
        </div>
        <h2 id="preview-title">{plan?.title || "Xem trước giáo án"}</h2>
        <p>{plan?.source || loadError || "Đang tải giáo án mẫu…"}</p>
        {plan && <div className="preview-meta" id="preview-meta">
          <span><span aria-hidden="true">◷</span>{plan.profile.duration_min} phút</span>
          <span><span aria-hidden="true">♙</span>{plan.profile.class_size} học sinh</span>
          <span><span aria-hidden="true">▤</span>{plan.activities.length} hoạt động</span>
        </div>}
      </header>
      <nav className="preview-nav" aria-label="Nội dung giáo án">
        {Object.entries(previewTabs).map(([key, label]) => (
          <button key={key} type="button" aria-pressed={tab === key} onClick={() => setTab(key)}>{label}</button>
        ))}
      </nav>
      <div className="preview-content" aria-live="polite">
        {plan && (tab === "activities" ? plan.activities.map((activity, index) => (
          <Activity key={`${plan.id}-${activity.id}`} activity={activity} index={index}
            planId={plan.id} onSave={onSave} initiallyOpen={openActivity === activity.id} />
        )) : (
          <>
            <ul className="learning-content">
              {(tab === "objectives" ? plan.objectives : plan.worksheet).map((item) => <li key={item}>{item}</li>)}
            </ul>
            {tab === "worksheet" && <details className="answer"><summary>Xem đáp án dành cho giáo viên</summary><p>{plan.answer}</p></details>}
          </>
        ))}
      </div>
    </section>
  );
}

export default function Workspace({ visible, plan, setPlan, profile, setProfile, tab, setTab, loading, loadError, onConnected }) {
  const [generating, setGenerating] = useState(false);
  const [message, setMessage] = useState(null);
  const [edited, setEdited] = useState(null);
  const previewRef = useRef(null);

  async function generate(event) {
    event.preventDefault();
    const sum = groups.reduce((total, [, key]) => total + Number(profile[key]), 0);
    if (sum !== 100) {
      event.currentTarget.elements.support_pct.focus();
      setMessage({ text: "Tổng tỷ lệ ba nhóm học sinh phải bằng 100%.", error: true });
      return;
    }
    setGenerating(true);
    setMessage(null);
    try {
      const saved = await api("/api/plans", "POST", profile);
      setTab("activities");
      setPlan(saved);
      setMessage({ text: `Đã tạo phiên bản ${saved.version}.` });
      onConnected();
      if (window.matchMedia("(max-width: 700px)").matches) {
        previewRef.current.scrollIntoView({ block: "start" });
      }
    } catch (error) {
      setMessage({ text: error.message, error: true });
    } finally {
      setGenerating(false);
    }
  }

  function saveEdit(saved, activityId) {
    setEdited({ planId: saved.id, activityId });
    setPlan(saved);
    setMessage({ text: `Đã lưu phiên bản ${saved.version}.` });
  }

  return (
    <section id="workspace" className="view" aria-labelledby="workspace-title" hidden={!visible}>
      <div className="hero">
        <div className="hero-copy">
          <span className="hero-context"><span aria-hidden="true" /> TOÁN 10 / TẬP 2</span>
          <h1 id="workspace-title">Soạn giáo án<br />phân hóa<span>.</span></h1>
          <p>Thiết kế một tiết học với ba mức hỗ trợ phù hợp với lớp của bạn.</p>
        </div>
        <Parabola />
      </div>
      <div className="workspace">
        <Settings profile={profile} setProfile={setProfile} loading={loading} generating={generating}
          onGenerate={generate} message={message} clearMessage={() => setMessage(null)} />
        <Preview plan={plan} tab={tab} setTab={setTab} onSave={saveEdit} previewRef={previewRef}
          openActivity={edited?.planId === plan?.id ? edited?.activityId : null} loadError={loadError} />
      </div>
    </section>
  );
}
