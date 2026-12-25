// Turns the findings of the validators, the answer check and the reviewer into one short list for the teacher:
// one entry per place in the lesson plan, saying what is wrong there in plain words.

const TIER_CODES = { support: "A", standard: "B", extension: "C" };

const FIX = "fix";
const LOOK = "look";
const NOTE = "note";

// Findings that are not about one answer. Codes missing here fall back to the reviewer's own sentence.
const GUIDE = {
  TIME_BUDGET_EXCEEDED: [FIX, "Tổng số phút các hoạt động dài hơn tiết học. Hãy rút ngắn một hoạt động."],
  MISSING_REQUIRED_TIER: [FIX, "Phiếu bài tập thiếu một mức so với cách chia nhóm của lớp."],
  MISSING_DIFFERENTIATED_ACTIVITY: [FIX, "Chưa có phiếu bài tập riêng cho từng nhóm học sinh."],
  FORBIDDEN_CONCEPT: [FIX, "Có kiến thức học sinh chưa được học."],
  EMPTY_ACTIVITIES: [FIX, "Giáo án chưa có hoạt động nào."],
  MISSING_OBJECTIVES: [FIX, "Giáo án chưa có mục tiêu."],
  OBJECTIVES_REQUIRED: [FIX, "Giáo án chưa có mục tiêu."],
  VALIDATOR_UNAVAILABLE: [LOOK, "Một bước kiểm tra tự động chưa chạy được. Bạn đọc kỹ lại phần này."],
  UNCOVERED_OBJECTIVE: [LOOK, "Có mục tiêu chưa được dạy hoặc luyện tập ở hoạt động nào."],
  STIGMATIZING_LABEL: [LOOK, "Cách gọi nhóm học sinh chưa phù hợp. Nên dùng Hỗ trợ, Tiêu chuẩn, Mở rộng."],
  ANSWER_LEAK_IN_STUDENT_TEXT: [LOOK, "Đề bài hoặc gợi ý có thể đã ghi sẵn đáp án."],
  CITATION_OUT_OF_SCOPE: [LOOK, "Nguồn SGK ghi ở đây thuộc bài khác."],
  CITATION_NOT_FOUND: [LOOK, "Nguồn SGK ghi ở đây không có trong sách."],
  CITATION_PAGE_MISMATCH: [LOOK, "Số trang SGK ghi chưa khớp với sách."],
  MISSING_CITATIONS: [LOOK, "Chưa ghi nguồn SGK."],
  INSUFFICIENT_BUFFER: [NOTE, "Thời gian dự phòng hơi ít."],
};

const ANSWER_CODES = new Set([
  "ANSWER_INCORRECT", "ARITHMETIC_ERROR", "MATH_VERIFICATION_FAILED", "MATH_VERIFICATION_ERROR",
  "MATH_VERIFICATION_UNSUPPORTED", "MATH_TASK_SPEC_MISMATCH", "ANSWER_NOT_CHECKED",
]);
// Remarks on how the plan is stored. A teacher can neither see nor change these.
const INTERNAL_RE = /VERIFICATION|BLOOM|UNKNOWN_OBJECTIVE_ID|EXIT_TICKET_ANSWER_FORMAT|SHARED_CORE|LEARNING_GAP|EQUIPMENT/;
// Shown even when the backend calls them critical: the teacher can only compare them with the textbook.
const SOURCE_RE = /CITATION|VALIDATOR_UNAVAILABLE/;
const ANSWER_CLAIM_RE = /ANSWER.*(?:INCORRECT|WRONG|ERROR|MISMATCH)|(?:INCORRECT|WRONG).*ANSWER/;

// An answer nobody has checked is not known to be wrong, so asking the AI means checking it, not rewriting it.
const EDITED_SINCE_CHECK = "Câu này đã sửa sau khi AI kiểm tra. Bạn giải nhanh lại để chắc đáp án đúng.";
const NOT_SOLVED_YET = "AI chưa giải lại được câu này. Bạn tự giải để chắc đáp án đúng.";
// Places the AI can rewrite by itself. Objectives and the class profile are the teacher's own choice.
const AI_PLACE_RE = /^(?:tier-|activity-|exit-|pivot-section$|answer-main$)/;
const AI_SECTION_CODES = new Set(["TIME_BUDGET_EXCEEDED", "MISSING_REQUIRED_TIER", "MISSING_DIFFERENTIATED_ACTIVITY"]);

const PLAIN_WORDS = [
  [/(hỗ trợ|tiêu chuẩn|mở rộng)\s+tier\b/gi, "mức $1"],
  [/\blearning[_ ]gaps?\b/gi, "phần học sinh còn yếu"],
  [/\b(?:phần\s+)?verification\b/gi, "phần tính lại bằng máy"],
  [/\b(?:tier|tầng)s?\s*['"“]?(support|standard|extension)['"”]?/gi, (_, tier) => `mức ${TIER_CODES[tier.toLowerCase()]}`],
  [/['"“]?\b(support|standard|extension)\b['"”]?(?:\s+tier)?/gi, (_, tier) => `mức ${TIER_CODES[tier.toLowerCase()]}`],
  [/\b(?:phần\s+)?teacher_action\b/gi, "phần Giáo viên"],
  [/\b(?:phần\s+)?student_action\b/gi, "phần Học sinh"],
  [/\bexpected_product\b/gi, "phần Sản phẩm"],
  [/\bexit[_ ]tickets?\b/gi, "câu kiểm tra cuối giờ"],
  [/\bpivot[_ ]rules?\b/gi, "phương án ứng biến"],
  [/\bshared_core\b/gi, "nhiệm vụ chung"],
  [/\b(?:tiers|tier)\b/gi, "mức"],
  [/\bhints?\b/gi, "gợi ý"],
  [/\btask\b/gi, "đề bài"],
  [/\banswer\b/gi, "đáp án"],
  [/\bbuffer\b/gi, "thời gian dự phòng"],
  [/\bprofile\b/gi, "thông tin lớp"],
  [/\bactivity\b/gi, "hoạt động"],
];

function isVietnamese(text) {
  if (/\b(?:the|which|and|with|states|exceeding)\b/i.test(text)) return false;
  const words = text.split(/\s+/).filter((word) => /\p{L}{2,}/u.test(word));
  const marked = words.filter((word) => /[À-ỹđĐ]/.test(word));
  return words.length > 0 && marked.length / words.length >= 0.35;
}

function plainSentence(text, plan) {
  let out = String(text || "").trim();
  if (!out || !isVietnamese(out)) return "";
  for (const [pattern, replacement] of PLAIN_WORDS) out = out.replace(pattern, replacement);
  plan.activities.forEach((activity, index) => {
    out = out.replace(new RegExp(`(?:hoạt động\\s+)?['"]?\\b${activity.id}\\b['"]?`, "gi"), `hoạt động ${index + 1}`);
  });
  // Field paths such as activities[2].tiers[0] mean nothing to a teacher.
  if (/[a-z]+_[a-z]+|\w+\[\d+\]/i.test(out.replace(/\$[^$]*\$/g, ""))) return "";
  if (out.length > 260) out = `${out.slice(0, 260).replace(/\s+\S*$/, "")}…`;
  return out[0].toUpperCase() + out.slice(1);
}

function listQuestions(plan) {
  const questions = [];
  plan.activities.forEach((activity, activityIndex) => {
    (activity.tiers || []).forEach((tier, tierIndex) => questions.push({
      key: `${activity.id}.${tier.tier}`.toLowerCase(),
      anchor: `tier-${tier.tier}`,
      place: `Phiếu bài tập mức ${TIER_CODES[tier.tier] || "?"}`,
      activityId: activity.id,
      paths: [`activities[${activityIndex}].tiers[${tierIndex}]`, `tiers[${tierIndex}]`],
      verification: tier.verification,
      text: plainText(`${tier.task} ${tier.answer}`),
      content: JSON.stringify([tier.task, tier.answer]),
      answer: tier.answer,
    }));
  });
  (plan.exit_ticket || []).forEach((item, index) => questions.push({
    key: String(item.id || `ET${index + 1}`).toLowerCase(),
    anchor: `exit-${item.id || `ET${index + 1}`}`,
    place: `Câu kiểm tra cuối giờ ${index + 1}`,
    activityId: null,
    paths: [`exit_ticket[${index}]`],
    text: plainText(`${item.question} ${item.answer}`),
    isChoice: item.options?.length > 0,
    content: JSON.stringify([item.question, item.options, item.answer]),
    answer: item.answer,
  }));
  return questions;
}

function questionOf(issue, questions) {
  const path = String(issue.field_path || "");
  const byPath = questions.find((question) => (
    question.paths.some((prefix) => path.startsWith(prefix))
    && (!question.activityId || !issue.activity_id || issue.activity_id === question.activityId)
  ));
  if (byPath || issue.activity_id || /\[\d+\]/.test(path)) return byPath;
  // The reviewer sometimes names or quotes a question instead of giving its path.
  const evidence = String(issue.evidence || "");
  const quotes = [...evidence.matchAll(/["“']([^"”]{15,}?)["”']/g)].map((match) => plainText(match[1]));
  return questions.find((question) => (
    (/^et\d+$/.test(question.key) && new RegExp(`\\b${question.key}\\b`, "i").test(evidence))
    || quotes.some((quote) => question.text.includes(quote))
  ));
}

function plainText(text) {
  return String(text || "").replace(/\s+/g, " ").trim().toLowerCase();
}

function placeOf(issue, plan) {
  const path = String(issue.field_path || "");
  const byPath = /^activities\[(\d+)\]/.exec(path);
  const index = byPath ? Number(byPath[1]) : plan.activities.findIndex((activity) => activity.id === issue.activity_id);
  if (/^pivot_rules/.test(path)) return { anchor: "pivot-section", place: "Phương án ứng biến" };
  if (/^exit_ticket/.test(path)) return { anchor: "exit-section", place: "Câu kiểm tra cuối giờ" };
  if (plan.activities[index]) {
    return { anchor: `activity-${plan.activities[index].id}`, place: `Hoạt động ${index + 1}`, activityId: plan.activities[index].id };
  }
  if (path === "answer") return { anchor: "answer-main", place: "Đáp án trọng tâm chung" };
  if (/^objectives/.test(path) || /OBJECTIVE/.test(issue.code)) return { anchor: "objectives-section", place: "Mục tiêu" };
  if (/^TIME|BUFFER/.test(issue.code)) return { section: "docx-sec-activities", place: "Thời gian các hoạt động" };
  if (/TIER|DIFFERENTIATED/.test(issue.code)) return { section: "docx-sec-worksheets", place: "Phiếu bài tập" };
  return { section: "docx-sec-objectives", place: "Cả giáo án" };
}

// The text a finding is about. Undefined for remarks on the whole lesson plan.
function partOf(plan, anchor, section) {
  const { activities } = plan;
  if (anchor?.startsWith("tier-")) {
    const { verification, ...tier } = activities.flatMap((activity) => activity.tiers || []).find((item) => `tier-${item.tier}` === anchor) || {};
    return tier;
  }
  if (anchor?.startsWith("activity-")) {
    const { tiers, ...activity } = activities.find((item) => `activity-${item.id}` === anchor) || {};
    return activity;
  }
  if (anchor === "objectives-section") return plan.objectives;
  if (anchor === "pivot-section") return plan.pivot_rules;
  if (anchor === "answer-main") return plan.answer;
  if (anchor === "exit-section") return plan.exit_ticket;
  if (anchor?.startsWith("exit-")) return listQuestions(plan).find((question) => question.anchor === anchor)?.content;
  if (section === "docx-sec-activities") return [plan.buffer_min, activities.map((activity) => activity.minutes)];
  if (section === "docx-sec-worksheets") return activities.map((activity) => activity.tiers);
  return undefined;
}

// The AI reads the whole plan again after every edit and may change its mind about text nobody touched.
// Each part therefore keeps the reviews that read exactly its present text, oldest first.
function reviewsOf(getPart, history) {
  const present = JSON.stringify(getPart(history[0].plan));
  const changedAt = history.findIndex((item) => JSON.stringify(getPart(item.plan)) !== present);
  return (changedAt < 0 ? history : history.slice(0, changedAt)).filter((item) => item.review).reverse();
}

function reviewIssuesOf(history) {
  const latest = history.find((item) => item.review);
  return history.flatMap((item) => (item.review?.issues || []).filter((issue) => {
    const question = questionOf(issue, listQuestions(item.plan));
    const { anchor, section } = question || placeOf(issue, item.plan);
    const getPart = (plan) => partOf(plan, anchor, section);
    return getPart(item.plan) === undefined ? item === latest : reviewsOf(getPart, history)[0] === item;
  }));
}

// "0.96/67.31*100 = 1.426, không phải 1.43%" is only a rounded number, not a wrong one.
function arithmeticFinding(evidence, plan, isConfirmed) {
  const match = /Phép tính sai: (.+) = (\S+), không phải (.+?)\.?$/.exec(evidence || "");
  if (!match) {
    // The reviewer's own remark. It may contradict its solution, and then the teacher has to decide.
    const remark = plainSentence(evidence, plan);
    return { level: isConfirmed ? LOOK : FIX, text: remark ? `AI nghi có phép tính sai: ${remark}` : "Đáp án có thể có một phép tính sai." };
  }
  const [expression, found, stated] = match.slice(1).map((part) => part.replace(/\*/g, " \\cdot "));
  const number = stated.replace(/\\?%/, "").replace(",", ".").trim();
  const decimals = /^-?\d+\.(\d+)$/.exec(number)?.[1].length ?? 0;
  // A percentage may be compared with the plain ratio, so 0.034% also matches 0.000344.
  const scales = stated.includes("%") ? [1, 100] : [1];
  const isRounded = /^-?\d+(?:\.\d+)?$/.test(number)
    && scales.some((scale) => Math.abs(Number(number) - Number(found) * scale) <= 0.51 * 10 ** -decimals);
  return isRounded
    ? { level: LOOK, text: `Máy tính ra $${found}$, đáp án ghi $${stated}$. Có thể chỉ do làm tròn.` }
    : { level: FIX, text: `Phép tính $${expression}$ phải bằng $${found}$, đáp án đang ghi $${stated}$.` };
}

// The verifier keeps decimals as fractions, so 1.186 comes back as 593/500.
function decimalFraction(fraction, top, bottom) {
  const isDecimal = Number(bottom) >= 50 && /^(?:2|5)+$/.test(primeFactors(Number(bottom)).join(""));
  return isDecimal ? String(Number(top) / Number(bottom)) : fraction;
}

function primeFactors(number) {
  const factors = [];
  for (let rest = number, factor = 2; rest > 1; factor += 1) {
    for (; rest % factor === 0; rest /= factor) factors.push(factor);
  }
  return factors;
}

function shownResult(value) {
  const parts = Array.isArray(value) ? value : typeof value === "object" && value !== null ? Object.values(value) : [value ?? ""];
  const text = parts.map((part) => String(part)
    .replace(/(-?\d+)\/(\d+)/g, decimalFraction)
    .replace(/^true$/i, "đúng").replace(/^false$/i, "sai")
    .replace(/\*/g, "·")).join("; ");
  return text.length <= 80 ? text : "";
}

// The teacher's "no change needed" holds as long as the finding and the answer stay the same.
function ignoreKey(plan, spot) {
  return JSON.stringify([plan.lesson_id, spot.id, spot.reasons, spot.answer]);
}

export function buildChecks(plan, snapshot, versions = [], ignoredKeys = []) {
  // Versions come newest first, so the ones after this plan are the ones it was made from.
  const position = versions.findIndex((item) => item.plan.id === plan.id);
  const history = position < 0 ? [snapshot] : versions.slice(position);
  const hasReview = history.some((item) => item.review);
  const questions = listQuestions(plan);
  const calculations = new Map((snapshot?.math_results || []).map((item) => [`${item.activity_id}.${item.tier}`.toLowerCase(), item]));
  const issues = [...(snapshot?.hard_issues || []), ...reviewIssuesOf(history)];

  const spots = new Map();
  const notes = [];
  const passed = [];
  function report(target, level, reason, extra = {}) {
    if (level === NOTE) {
      if (!notes.some((note) => note.place === target.place && note.text === reason)) notes.push({ place: target.place, text: reason });
      return;
    }
    const id = target.anchor || target.section;
    const spot = spots.get(id) || { ...target, id, level: LOOK, reasons: [] };
    if (level === FIX && spot.level !== FIX) {
      spot.level = FIX;
      spot.reasons.unshift(reason);
    } else if (!spot.reasons.includes(reason)) {
      spot.reasons.push(reason);
    }
    spots.set(id, Object.assign(spot, extra));
  }

  let confirmed = 0;
  let calculated = 0;
  for (const question of questions) {
    const target = { anchor: question.anchor, place: question.place, activityId: question.activityId };
    const own = issues.filter((issue) => questionOf(issue, questions) === question);
    const sameQuestion = (item) => listQuestions(item).find((other) => other.key === question.key);
    const reviews = reviewsOf((item) => sameQuestion(item)?.content, history);
    const verdicts = reviews.map((item) => (
      (item.review.answer_checks || []).find((check) => check.id.trim().toLowerCase() === question.key)
    )).filter(Boolean);
    const wrong = verdicts.find((item) => !item.correct);
    const isDisputed = Boolean(wrong) && verdicts.some((item) => item.correct);
    const verdict = wrong || verdicts[0];
    // A calculation written for an older answer cannot judge the new one.
    const isOldCalculation = history.some((item) => {
      const other = sameQuestion(item.plan);
      return other && other.content !== question.content
        && JSON.stringify(other.verification) === JSON.stringify(question.verification);
    });
    const calculation = isOldCalculation ? null : calculations.get(question.key);
    const shown = { answer: question.answer };
    if (verdict?.correct) confirmed += 1;
    if (calculation?.status === "PASS") calculated += 1;

    if (isDisputed) {
      report(target, LOOK, question.isChoice
        ? "AI giải câu này hai lần và chọn hai phương án khác nhau. Có thể câu này có hai phương án đúng."
        : "AI giải câu này hai lần ra hai kết quả khác nhau. Bạn tự giải để biết bên nào đúng.", {
        ...shown, aiResult: wrong.result,
      });
    } else if (wrong) {
      report(target, FIX, "AI giải lại ra kết quả khác với đáp án đang ghi.", { ...shown, aiResult: verdict.result });
    } else {
      for (const issue of own.filter((item) => item.code === "ARITHMETIC_ERROR")) {
        const finding = arithmeticFinding(issue.evidence, plan, verdict?.correct);
        report(target, finding.level, finding.text, shown);
      }
    }
    if (calculation?.status === "FAIL") {
      const [found, stated] = [shownResult(calculation.computed_answer), shownResult(calculation.expected_answer)];
      report(target, FIX, found && stated
        ? `Máy tính lại ra ${found}, đáp án đang ghi ${stated}.`
        : "Máy tính lại ra kết quả khác với đáp án đang ghi.", shown);
    } else if (calculation?.status === "ERROR") {
      report(target, LOOK, "Máy không đọc được phép tính ở câu này. Bạn tự tính lại.", shown);
    }
    if (hasReview && !verdict) {
      report(target, LOOK, reviews.length === 0 ? EDITED_SINCE_CHECK : NOT_SOLVED_YET, shown);
    }
    for (const issue of own) {
      if (ANSWER_CODES.has(issue.code)) continue;
      if (issue.code === "SCOPE_KEYWORD_WARNING") {
        const keyword = /từ khóa vượt chương trình '([^']+)'/.exec(issue.evidence)?.[1];
        report(target, LOOK, keyword ? `Có nhắc tới “${keyword}”, học sinh chưa học phần này.` : "Có thể có kiến thức học sinh chưa học.", shown);
      } else {
        // The AI solved the question without seeing the answer and agreed with it; its later remark is only a doubt.
        const isDoubt = verdict?.correct && issue.source === "critic" && ANSWER_CLAIM_RE.test(issue.code);
        reportGeneral(isDoubt ? { ...issue, severity: "major" } : issue, target, shown);
      }
    }
    if (verdict?.correct && !spots.has(question.anchor)) {
      passed.push({ ...target, how: calculation?.status === "PASS" ? "AI giải lại và máy tính lại đều khớp" : "AI giải lại khớp đáp án" });
    }
  }

  function reportGeneral(issue, target, extra) {
    const known = GUIDE[issue.code];
    const isCritical = issue.severity === "critical";
    if (!known && !isCritical && INTERNAL_RE.test(issue.code)) return;
    const level = isCritical && !SOURCE_RE.test(issue.code)
      ? FIX : known?.[0] || (issue.severity === "major" ? LOOK : NOTE);
    const own = plainSentence(issue.evidence, plan) || plainSentence(issue.suggestion, plan);
    const fallback = /GROUP/.test(issue.code)
      ? "Số học sinh trong các nhóm chưa khớp với sĩ số lớp."
      : /^TIME/.test(issue.code) ? "Số phút ghi ở phần này chưa khớp nhau." : "";
    // A small remark without a readable sentence helps nobody; a serious one still has to be shown.
    const text = known?.[1] || own || fallback || (level === NOTE ? "" : "Phần này có chỗ chưa khớp. Bạn đọc lại giúp.");
    if (text) report(target, level, text, AI_SECTION_CODES.has(issue.code) ? { ...extra, canAskAi: true } : extra);
  }
  for (const issue of issues) {
    if (questionOf(issue, questions) || (ANSWER_CODES.has(issue.code) && issue.severity !== "critical")) continue;
    reportGeneral(issue, placeOf(issue, plan));
  }

  const order = [...plan.activities.map((activity) => `activity-${activity.id}`), ...questions.map((question) => question.anchor)];
  const all = [...spots.values()].map((spot) => ({
    ...spot,
    key: ignoreKey(plan, spot),
    canAskAi: spot.canAskAi || AI_PLACE_RE.test(spot.id),
    recheckOnly: spot.reasons.every((reason) => reason === EDITED_SINCE_CHECK || reason === NOT_SOLVED_YET),
  })).sort((a, b) => (
    (a.level === FIX ? 0 : 1) - (b.level === FIX ? 0 : 1) || order.indexOf(a.anchor) - order.indexOf(b.anchor)
  ));
  const list = all.filter((spot) => !ignoredKeys.includes(spot.key));
  return {
    spots: list,
    ignored: all.filter((spot) => ignoredKeys.includes(spot.key)),
    passed,
    notes,
    confirmed,
    calculated,
    total: questions.length,
    hasReview,
    fixCount: list.filter((spot) => spot.level === FIX).length,
    lookCount: list.filter((spot) => spot.level === LOOK).length,
  };
}
