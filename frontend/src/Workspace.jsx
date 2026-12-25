import { useEffect, useMemo, useRef, useState } from "react";
import { api, exportUrl } from "./api";
import MathText from "./MathText";
import Parabola from "./Parabola";

const groups = [
  ["support", "support_pct", "Hỗ trợ"],
  ["standard", "standard_pct", "Tiêu chuẩn"],
  ["extension", "extension_pct", "Mở rộng"],
];
const DURATION_PRESETS = [45, 90];
const DISTRIBUTION_PRESETS = [
  { id: "balanced", label: "Cân bằng", ratio: "30/50/20", support_pct: 30, standard_pct: 50, extension_pct: 20 },
  { id: "support", label: "Hỗ trợ nhiều", ratio: "50/40/10", support_pct: 50, standard_pct: 40, extension_pct: 10 },
  { id: "advanced", label: "Khá giỏi", ratio: "10/50/40", support_pct: 10, standard_pct: 50, extension_pct: 40 },
];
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
  remember: { moet: "Nhận biết", badge: "Nhận biết · Bloom 1", short: "Nhớ" },
  understand: { moet: "Thông hiểu", badge: "Thông hiểu · Bloom 2", short: "Hiểu" },
  apply: { moet: "Vận dụng", badge: "Vận dụng · Bloom 3", short: "Vận dụng" },
  analyze: { moet: "Vận dụng cao", badge: "Vận dụng cao · Bloom 4", short: "Phân tích" },
  evaluate: { moet: "Vận dụng cao", badge: "Vận dụng cao · Bloom 5", short: "Đánh giá" },
  create: { moet: "Vận dụng cao", badge: "Vận dụng cao · Bloom 6", short: "Sáng tạo" },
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
const mathStatusLabels = {
  PASS: "PASS",
  FAIL: "FAIL",
  UNSUPPORTED: "Chưa hỗ trợ tự động",
  ERROR: "Lỗi kiểm toán",
};
const mathProblemTypeLabels = {
  quadratic_vertex: "Đỉnh parabol",
  quadratic_roots: "Nghiệm tam thức bậc hai",
  combinatorics: "Hoán vị · Chỉnh hợp · Tổ hợp",
  binomial_term: "Nhị thức Newton",
  classical_probability: "Xác suất cổ điển",
  finite_set: "Tập hợp hữu hạn",
  sample_stats: "Số đặc trưng mẫu số liệu",
  linear_inequality_point: "Miền nghiệm BPT bậc nhất",
  numeric_expression: "Biểu thức số học",
  unsupported: "Bài tự luận / thực tế",
};
const severityLabels = {
  critical: "Chặn",
  major: "Quan trọng",
  minor: "Nhẹ",
};

const WARNING_CODE_MESSAGES = {
  TIME_BUDGET_EXCEEDED:
    "Tổng thời lượng các hoạt động và thời gian đệm đang vượt ngân sách tiết học — bạn có thể rút ngắn một hoạt động.",
  INSUFFICIENT_BUFFER:
    "Thời gian đệm dự phòng hơi ít so với thời lượng tiết học — nên cân nhắc chừa vài phút xử lý tình huống.",
  MATH_VERIFICATION_UNSUPPORTED:
    "Một số bài tập mở/thực tế chưa thuộc dạng kiểm chứng tự động — giáo viên vui lòng soát nhanh đáp án.",
  MATH_VERIFICATION_FAILED:
    "Phát hiện một số phép tính có thể sai đáp số — hãy kiểm tra lại trong tab Kiểm định trước khi dạy.",
  ANSWER_INCORRECT:
    "Hệ thống giải lại và thấy có đáp án chưa đúng — hãy xem tab Kiểm định và sửa trước khi dạy.",
  ARITHMETIC_ERROR:
    "Có phép tính trong đáp án cho kết quả sai — hãy xem tab Kiểm định và tính lại.",
  ANSWER_NOT_CHECKED:
    "Một số đáp án chưa được giải kiểm lại — giáo viên vui lòng tự giải các câu này.",
  MATH_VERIFICATION_ERROR:
    "Không kiểm chứng tự động được một biểu thức toán — giáo viên nên kiểm tra thủ công câu đó.",
  MATH_TASK_SPEC_MISMATCH:
    "Đề bài và thông số kiểm chứng toán chưa thật sự khớp — giáo viên vui lòng đối chiếu lại đáp án.",
  WORKFLOW_PATCH:
    "Bước tự động tinh chỉnh gặp gián đoạn kết nối API; hệ thống đang giữ bản đã đánh giá tốt nhất để bạn rà soát.",
  WORKFLOW_REVIEW:
    "Bước phản biện tự động chưa hoàn tất do gián đoạn API; giáo án đã tạo xong nhưng nên soát lại trước khi lên lớp.",
  SCOPE_KEYWORD_WARNING:
    "Có từ khóa có thể vượt nhẹ phạm vi chương trình hiện tại — bạn nên rà lại trong tab Kiểm định.",
  UNCOVERED_OBJECTIVE:
    "Một số mục tiêu bài học chưa được phủ đầy đủ trong các hoạt động — nên bổ sung nếu cần.",
  UNKNOWN_OBJECTIVE_ID:
    "Liên kết mã mục tiêu bài học có chỗ chưa đồng bộ — vui lòng xem nhanh mục Mục tiêu & Điều phối.",
  INVALID_CITATION:
    "Một vài trích dẫn nguồn SGK chưa hợp lệ — hãy kiểm tra lại trong tab Nguồn SGK.",
  ANSWER_LEAK_IN_STUDENT_TEXT:
    "Có gợi ý hoặc đề bài ghi sẵn đáp án — hệ thống sẽ ẩn câu đó trong phiếu học sinh, bạn nên viết lại.",
};

const CHECK_LEVEL_META = {
  must_fix: { label: "Cần sửa trước khi dạy", className: "must-fix", rank: 0 },
  should_check: { label: "Nên kiểm tra kỹ", className: "should-check", rank: 1 },
  quick_look: { label: "Soát nhanh", className: "quick-look", rank: 2 },
};

const ISSUE_TEACHER_GUIDE = {
  ANSWER_INCORRECT: {
    title: "Đáp án hiện tại có thể bị sai",
    action: "Tự giải lại câu này và sửa lại đáp án trước khi dạy.",
    level: "must_fix",
  },
  ARITHMETIC_ERROR: {
    title: "Có phép tính bị tính sai trong đáp án",
    action: "Tính lại từng bước số học trong lời giải rồi cập nhật lại kết quả.",
    level: "must_fix",
  },
  MATH_VERIFICATION_FAILED: {
    title: "Phép tính tự kiểm báo đáp số không khớp",
    action: "Đối chiếu lại đề bài và từng bước tính trong đáp án.",
    level: "must_fix",
  },
  MATH_VERIFICATION_ERROR: {
    title: "Chưa tính kiểm được một biểu thức toán",
    action: "Tự kiểm tra nhanh kết quả câu toán này bằng tay hoặc máy tính.",
    level: "should_check",
  },
  MATH_TASK_SPEC_MISMATCH: {
    title: "Đề bài và phép tính tự kiểm chưa khớp số",
    action: "Đối chiếu lại số liệu trong đề bài và đáp án để chắc chắn không lệch dữ kiện.",
    level: "should_check",
  },
  MATH_VERIFICATION_UNSUPPORTED: {
    title: "Câu lý thuyết / bài tập mở chưa kiểm tự động được",
    action: "Soát nhanh lại đề bài và đáp án trước khi in phiếu.",
    level: "quick_look",
  },
  ANSWER_NOT_CHECKED: {
    title: "Câu này chưa được giải kiểm lại",
    action: "Giáo viên tự giải nhanh để xác nhận đáp án đúng.",
    level: "should_check",
  },
  ANSWER_LEAK_IN_STUDENT_TEXT: {
    title: "Đề bài hoặc gợi ý có thể làm lộ đáp án",
    action: "Kiểm tra lại câu chữ phần học sinh xem có vô tình ghi sẵn kết quả không.",
    level: "should_check",
  },
  TIME_BUDGET_EXCEEDED: {
    title: "Tổng thời lượng vượt quá số phút tiết học",
    action: "Rút ngắn thời gian ở một hoạt động để đủ thời gian dự phòng.",
    level: "must_fix",
  },
  INSUFFICIENT_BUFFER: {
    title: "Thời gian dự phòng hơi ít",
    action: "Nên chừa thêm vài phút để chuyển ý và hỗ trợ học sinh.",
    level: "quick_look",
  },
  UNCOVERED_OBJECTIVE: {
    title: "Chưa đủ hoạt động phủ mục tiêu bài học",
    action: "Kiểm tra lại xem mục tiêu này đã được dạy hoặc luyện tập chưa.",
    level: "should_check",
  },
  UNKNOWN_OBJECTIVE_ID: {
    title: "Liên kết mục tiêu bài học chưa đồng bộ",
    action: "Xem lại bảng mục tiêu và gắn lại hoạt động phù hợp.",
    level: "quick_look",
  },
  SCOPE_KEYWORD_WARNING: {
    title: "Có thể chứa kiến thức vượt khung bài hiện tại",
    action: "Đọc lại để chắc chắn không dùng khái niệm học sinh chưa học.",
    level: "should_check",
  },
  STIGMATIZING_LABEL: {
    title: "Cách gọi nhóm học sinh chưa phù hợp",
    action: "Đổi sang nhãn trung tính: Hỗ trợ / Tiêu chuẩn / Mở rộng.",
    level: "should_check",
  },
  CITATION_OUT_OF_SCOPE: {
    title: "Trích dẫn SGK nằm ngoài phạm vi bài đã học",
    action: "Kiểm tra lại nguồn SGK và thay bằng mục phù hợp với bài hiện tại.",
    level: "should_check",
  },
  CITATION_NOT_FOUND: {
    title: "Có mã nguồn SGK không tồn tại",
    action: "Xóa hoặc kiểm tra lại trích dẫn trong danh mục nguồn SGK.",
    level: "should_check",
  },
  CITATION_PAGE_MISMATCH: {
    title: "Số trang sách giáo khoa ghi chưa khớp",
    action: "Đối chiếu lại số trang in trên SGK trước khi dạy.",
    level: "quick_look",
  },
  MISSING_CITATIONS: {
    title: "Thiếu trích dẫn nguồn sách giáo khoa",
    action: "Gắn bổ sung nguồn SGK để dễ đối chiếu khi giảng bài.",
    level: "quick_look",
  },
  INVALID_CITATION: {
    title: "Có trích dẫn nguồn SGK chưa hợp lệ",
    action: "Mở tab Nguồn SGK để rà lại các mục trích dẫn.",
    level: "should_check",
  },
  MISSING_REQUIRED_TIER: {
    title: "Thiếu một mức trong phiếu học tập phân hóa",
    action: "Kiểm tra phiếu 3 tầng đã có đủ các nhóm theo tỷ lệ lớp chưa.",
    level: "must_fix",
  },
  MISSING_DIFFERENTIATED_ACTIVITY: {
    title: "Thiếu hoạt động luyện tập phân hóa 3 tầng",
    action: "Bổ sung phần nhiệm vụ phân hóa cho các nhóm học sinh.",
    level: "must_fix",
  },
  EXIT_TICKET_ANSWER_FORMAT: {
    title: "Cách ghi đáp án cuối giờ chưa đồng nhất",
    action: "Soát lại chữ cái đáp án (nên ghi gọn dạng A, B, C hoặc D).",
    level: "quick_look",
  },
  WORKFLOW_PATCH: {
    title: "Bước tự sửa lỗi bị gián đoạn",
    action: "Hệ thống đang giữ bản đã đánh giá tốt nhất; bạn rà lại trước khi in.",
    level: "should_check",
  },
  WORKFLOW_REVIEW: {
    title: "Bước rà soát tự động chưa chạy xong",
    action: "Giáo án đã tạo xong nhưng bạn nên đọc kỹ toàn bộ trước khi dạy.",
    level: "should_check",
  },
};

const HAS_MATH_SYNTAX_RE = /\$|\\[a-zA-Z]+|\^|_|(?:sqrt|frac)\s*[\[{]/;
const EXCERPT_MATH_SPAN_RE =
  /\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<!\\)\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$/g;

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

function shortExcerpt(text, maxLen = 72) {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (!clean) return "";
  if (clean.length <= maxLen) return clean;
  let cut = maxLen - 1;
  const re = new RegExp(EXCERPT_MATH_SPAN_RE.source, "g");
  let match;
  while ((match = re.exec(clean)) !== null) {
    const start = match.index;
    const end = match.index + match[0].length;
    if (start < cut && end > cut) {
      cut = end <= maxLen + 40 ? end : start;
      break;
    }
    if (start >= cut) break;
  }
  const head = clean.slice(0, cut).trim();
  return cut < clean.length ? `${head}…` : head;
}

function fieldPartLabel(pathStr) {
  const p = String(pathStr || "").toLowerCase();
  if (p.includes("verification")) return "Đề bài & đáp án";
  if (p.includes("answer")) return "Đáp án";
  if (p.includes("hint")) return "Gợi ý";
  if (p.includes("expected_product")) return "Sản phẩm dự kiến";
  if (p.includes("task")) return "Đề bài";
  if (p.includes("minute")) return "Thời lượng";
  if (p.includes("objective")) return "Mục tiêu";
  return "";
}

function resolveCheckTarget(plan, { code, activity_id, field_path, tier, questionId } = {}) {
  const activities = plan?.activities || [];
  const exitItems = plan?.exit_ticket || [];
  const rawPath = String(field_path || "").trim();
  const part = fieldPartLabel(rawPath);

  // Exit Ticket matching
  let resolvedExitId = questionId && /^et/i.test(String(questionId)) ? String(questionId) : null;
  if (!resolvedExitId) {
    const etIdxMatch = rawPath.match(/^exit_ticket\[(\d+)\]/i);
    if (etIdxMatch) {
      const idx = Number(etIdxMatch[1]);
      resolvedExitId = exitItems[idx]?.id || `ET${idx + 1}`;
    } else if (/^exit_ticket/i.test(rawPath)) {
      const etIdMatch = rawPath.match(/^exit_ticket\[([^\]]+)\]/i);
      if (etIdMatch) resolvedExitId = etIdMatch[1];
    }
  }
  if (!resolvedExitId && String(code || "").toUpperCase().startsWith("EXIT_TICKET")) {
    return {
      location: "Phiếu 3 tầng · Câu kiểm tra cuối giờ (Exit Ticket)",
      targetTab: "worksheet",
      targetActivityId: null,
      targetAnchor: exitItems[0]?.id ? `exit-${exitItems[0].id}` : "exit-section",
      jumpLabel: "Mở câu cuối giờ →",
    };
  }
  if (resolvedExitId) {
    const displayId = resolvedExitId.toUpperCase();
    return {
      location: `Phiếu 3 tầng · Câu kiểm tra cuối giờ ${displayId}${part ? ` — ${part}` : ""}`,
      targetTab: "worksheet",
      targetActivityId: null,
      targetAnchor: `exit-${resolvedExitId}`,
      jumpLabel: `Mở câu ${displayId} →`,
    };
  }

  // Activity lookup
  let actIndex = -1;
  if (activity_id) {
    actIndex = activities.findIndex((a) => a.id === activity_id);
  }
  if (actIndex === -1) {
    const actMatch = rawPath.match(/^activities\[(\d+)\]/i);
    if (actMatch) {
      const idx = Number(actMatch[1]);
      if (idx >= 0 && idx < activities.length) actIndex = idx;
    }
  }
  const act = actIndex >= 0 ? activities[actIndex] : null;

  // Tier lookup
  let resolvedTier = tier || null;
  if (!resolvedTier) {
    const tierMatch = rawPath.match(/tiers\[(\d+)\]/i);
    if (tierMatch && act?.tiers) {
      const tIdx = Number(tierMatch[1]);
      resolvedTier = act.tiers[tIdx]?.tier || null;
    } else if (questionId && String(questionId).includes(".")) {
      const maybeTier = String(questionId).split(".").pop();
      if (tierMeta[maybeTier]) resolvedTier = maybeTier;
    }
  }
  if (resolvedTier && tierMeta[resolvedTier]) {
    const [tCode, tLabel] = tierMeta[resolvedTier];
    return {
      location: `Phiếu 3 tầng · Mức ${tCode} (${tLabel})${part ? ` — ${part}` : ""}`,
      targetTab: "worksheet",
      targetActivityId: null,
      targetAnchor: `tier-${resolvedTier}`,
      jumpLabel: `Mở Phiếu Mức ${tCode} →`,
    };
  }

  // Plan-level targets
  if (/pivot_rules/i.test(rawPath)) {
    return {
      location: "Mục tiêu & Điều phối · Phương án ứng biến (Live Pivot)",
      targetTab: "objectives",
      targetActivityId: null,
      targetAnchor: "pivot-section",
      jumpLabel: "Mở mục Điều phối →",
    };
  }
  if (
    /source_chunk_ids|^source$/i.test(rawPath) ||
    ["CITATION_OUT_OF_SCOPE", "CITATION_NOT_FOUND", "CITATION_PAGE_MISMATCH", "MISSING_CITATIONS", "INVALID_CITATION"].includes(code)
  ) {
    return {
      location: "Nguồn SGK · Danh mục trích dẫn",
      targetTab: "sources",
      targetActivityId: null,
      targetAnchor: null,
      jumpLabel: "Mở tab Nguồn SGK →",
    };
  }
  if (
    /^objectives$/i.test(rawPath) ||
    ["UNCOVERED_OBJECTIVE", "UNKNOWN_OBJECTIVE_ID"].includes(code)
  ) {
    return {
      location: "Mục tiêu & Điều phối · Mục tiêu bài học",
      targetTab: "objectives",
      targetActivityId: null,
      targetAnchor: "objectives-section",
      jumpLabel: "Mở mục Mục tiêu →",
    };
  }
  if (["MISSING_REQUIRED_TIER", "MISSING_DIFFERENTIATED_ACTIVITY"].includes(code)) {
    return {
      location: "Phiếu 3 tầng · Bài tập phân hóa",
      targetTab: "worksheet",
      targetActivityId: null,
      targetAnchor: null,
      jumpLabel: "Mở Phiếu 3 tầng →",
    };
  }
  if (act) {
    const actNum = actIndex + 1;
    return {
      location: `Tiến trình · Hoạt động ${actNum}: ${act.title} (${act.minutes} phút)${part ? ` — ${part}` : ""}`,
      targetTab: "activities",
      targetActivityId: act.id,
      targetAnchor: `activity-${act.id}`,
      jumpLabel: `Mở Hoạt động ${actNum} →`,
    };
  }
  if (code === "TIME_BUDGET_EXCEEDED" || code === "INSUFFICIENT_BUFFER") {
    return {
      location: "Tiến trình · Phân bổ thời lượng tiết học",
      targetTab: "activities",
      targetActivityId: null,
      targetAnchor: null,
      jumpLabel: "Mở tab Tiến trình →",
    };
  }
  return {
    location: "Toàn bộ giáo án",
    targetTab: "activities",
    targetActivityId: null,
    targetAnchor: null,
    jumpLabel: "Mở tab Tiến trình →",
  };
}

function buildQuestionCheckRows(plan, snapshot) {
  if (!plan) return [];
  const answerChecks = snapshot?.review?.answer_checks || [];
  const checkById = new Map();
  for (const ac of answerChecks) {
    if (ac?.id) checkById.set(String(ac.id).trim().toLowerCase(), ac);
  }
  const mathResults = snapshot?.math_results || [];
  const mathByKey = new Map();
  for (const mr of mathResults) {
    if (mr?.activity_id && mr?.tier) {
      mathByKey.set(`${mr.activity_id}.${mr.tier}`.toLowerCase(), mr);
    }
  }
  const allIssues = [...(snapshot?.hard_issues || []), ...(snapshot?.review?.issues || [])];
  const hasIssueFor = (predicate) => allIssues.filter(predicate);
  const rows = [];

  for (const act of plan.activities || []) {
    for (let tIdx = 0; tIdx < (act.tiers || []).length; tIdx += 1) {
      const task = act.tiers[tIdx];
      const key = `${act.id}.${task.tier}`.toLowerCase();
      const [tCode, tLabel] = tierMeta[task.tier] || ["?", task.tier];
      const ac = checkById.get(key) || null;
      const mr = mathByKey.get(key) || null;
      const relatedIssues = hasIssueFor((issue) => {
        const fp = String(issue.field_path || "").toLowerCase();
        const sameAct = !issue.activity_id || issue.activity_id === act.id;
        return sameAct && (fp.includes(`tiers[${tIdx}]`) || fp.endsWith(`.${task.tier}`));
      });
      const codes = new Set(relatedIssues.map((i) => i.code));
      const hasMustFix =
        ac?.correct === false ||
        mr?.status === "FAIL" ||
        codes.has("ANSWER_INCORRECT") ||
        codes.has("ARITHMETIC_ERROR") ||
        codes.has("MATH_VERIFICATION_FAILED");
      const hasShouldCheck =
        mr?.status === "ERROR" ||
        codes.has("MATH_TASK_SPEC_MISMATCH") ||
        codes.has("ANSWER_LEAK_IN_STUDENT_TEXT") ||
        codes.has("MATH_VERIFICATION_ERROR");
      const hasUnsupported = mr?.status === "UNSUPPORTED" || codes.has("MATH_VERIFICATION_UNSUPPORTED");

      let actionText = "Yên tâm dùng";
      let actionTone = "ok";
      if (hasMustFix) {
        actionText = "Cần sửa";
        actionTone = "fail";
      } else if (hasShouldCheck) {
        actionText = "Kiểm tra kỹ";
        actionTone = "warn";
      } else if (!ac && snapshot?.review) {
        actionText = "Tự giải kiểm";
        actionTone = "warn";
      } else if (hasUnsupported) {
        actionText = "Soát nhanh đáp án";
        actionTone = "info";
      }

      rows.push({
        id: `tier-${task.tier}-${act.id}`,
        label: `Mức ${tCode} — ${tLabel}`,
        excerpt: shortExcerpt(task.task),
        answerStatus: ac ? (ac.correct ? "match" : "mismatch") : "unchecked",
        sympyStatus: mr ? mr.status : null,
        actionText,
        actionTone,
        targetTab: "worksheet",
        targetAnchor: `tier-${task.tier}`,
      });
    }
  }

  for (let idx = 0; idx < (plan.exit_ticket || []).length; idx += 1) {
    const item = plan.exit_ticket[idx];
    const eid = item.id || `ET${idx + 1}`;
    const ac = checkById.get(eid.toLowerCase()) || checkById.get(`et${idx + 1}`) || null;
    const relatedIssues = hasIssueFor((issue) => {
      const fp = String(issue.field_path || "").toLowerCase();
      return fp.startsWith(`exit_ticket[${idx}]`) || fp.includes(eid.toLowerCase());
    });
    const codes = new Set(relatedIssues.map((i) => i.code));
    const hasMustFix =
      ac?.correct === false || codes.has("ANSWER_INCORRECT") || codes.has("ARITHMETIC_ERROR");
    const hasQuick = codes.has("EXIT_TICKET_ANSWER_FORMAT");

    let actionText = "Yên tâm dùng";
    let actionTone = "ok";
    if (hasMustFix) {
      actionText = "Cần sửa";
      actionTone = "fail";
    } else if (!ac && snapshot?.review) {
      actionText = "Tự giải kiểm";
      actionTone = "warn";
    } else if (hasQuick) {
      actionText = "Soát định dạng";
      actionTone = "info";
    }

    rows.push({
      id: `exit-${eid}`,
      label: `Câu cuối giờ ${eid}`,
      excerpt: shortExcerpt(item.question),
      answerStatus: ac ? (ac.correct ? "match" : "mismatch") : "unchecked",
      sympyStatus: "NA",
      actionText,
      actionTone,
      targetTab: "worksheet",
      targetAnchor: `exit-${eid}`,
    });
  }

  return rows;
}

function buildTeacherCheckItems(plan, snapshot, auditIssues) {
  if (!plan) return [];
  const items = [];
  const seenKeys = new Set();

  const pushItem = (raw) => {
    const guide = ISSUE_TEACHER_GUIDE[raw.code] || {
      title: "Mục này cần giáo viên xem lại",
      action: raw.suggestion || raw.evidence || "Mở đúng vị trí bên dưới để rà soát nội dung.",
      level: raw.severity === "critical" ? "must_fix" : raw.severity === "major" ? "should_check" : "quick_look",
    };
    const target = resolveCheckTarget(plan, raw);
    const dedupeKey = `${raw.code}|${target.location}`;
    if (seenKeys.has(dedupeKey)) return;
    seenKeys.add(dedupeKey);
    items.push({
      id: dedupeKey,
      code: raw.code,
      level: guide.level,
      title: guide.title,
      action: guide.action,
      ...target,
    });
  };

  for (const issue of auditIssues || []) {
    pushItem({
      code: issue.code,
      severity: issue.severity,
      activity_id: issue.activity_id,
      field_path: issue.field_path,
      evidence: issue.evidence,
      suggestion: issue.suggestion,
    });
  }

  // Merge math_results if not already represented by an identical auditIssue
  for (const mr of snapshot?.math_results || []) {
    if (mr.status === "PASS") continue;
    const code =
      mr.status === "FAIL"
        ? "MATH_VERIFICATION_FAILED"
        : mr.status === "ERROR"
          ? "MATH_VERIFICATION_ERROR"
          : "MATH_VERIFICATION_UNSUPPORTED";
    const target = resolveCheckTarget(plan, { code, activity_id: mr.activity_id, tier: mr.tier });
    const existsForSameTier = items.some((it) => it.code === code && it.targetAnchor === target.targetAnchor);
    if (!existsForSameTier) {
      pushItem({ code, activity_id: mr.activity_id, tier: mr.tier });
    }
  }

  // Merge answer_checks failures or missing checks
  const answerChecks = snapshot?.review?.answer_checks || [];
  const checkById = new Map();
  for (const ac of answerChecks) {
    if (ac?.id) checkById.set(String(ac.id).trim().toLowerCase(), ac);
  }
  for (const ac of answerChecks) {
    if (ac?.correct === false) {
      const idStr = String(ac.id || "");
      const [partA, partB] = idStr.includes(".") ? idStr.split(".") : [null, null];
      pushItem({
        code: "ANSWER_INCORRECT",
        activity_id: partA || null,
        tier: partB || null,
        questionId: idStr,
      });
    }
  }
  if (snapshot?.review) {
    for (const act of plan.activities || []) {
      for (const task of act.tiers || []) {
        const key = `${act.id}.${task.tier}`.toLowerCase();
        if (!checkById.has(key)) {
          pushItem({ code: "ANSWER_NOT_CHECKED", activity_id: act.id, tier: task.tier, questionId: key });
        }
      }
    }
    for (let idx = 0; idx < (plan.exit_ticket || []).length; idx += 1) {
      const eid = plan.exit_ticket[idx].id || `ET${idx + 1}`;
      if (!checkById.has(eid.toLowerCase()) && !checkById.has(`et${idx + 1}`)) {
        pushItem({ code: "ANSWER_NOT_CHECKED", questionId: eid });
      }
    }
  }

  items.sort((a, b) => (CHECK_LEVEL_META[a.level]?.rank ?? 9) - (CHECK_LEVEL_META[b.level]?.rank ?? 9));
  return items;
}

function buildVerificationGates(plan, snapshot, questionRows, checkItems) {
  const mustFixCore = checkItems.filter((it) =>
    ["TIME_BUDGET_EXCEEDED", "UNCOVERED_OBJECTIVE", "MISSING_REQUIRED_TIER", "MISSING_DIFFERENTIATED_ACTIVITY", "CITATION_OUT_OF_SCOPE", "CITATION_NOT_FOUND"].includes(it.code),
  );
  const totalQ = questionRows.length;
  const matchedQ = questionRows.filter((r) => r.answerStatus === "match").length;
  const mismatchedQ = questionRows.filter((r) => r.answerStatus === "mismatch").length;

  const mathItems = snapshot?.math_results || [];
  const mathPass = mathItems.filter((m) => m.status === "PASS").length;
  const mathFail = mathItems.filter((m) => m.status === "FAIL" || m.status === "ERROR").length;

  const reviewAlerts = checkItems.filter((it) => it.level === "must_fix" || it.level === "should_check");

  return [
    {
      label: "Khung giờ, mục tiêu & nguồn SGK",
      status: mustFixCore.length === 0 ? "ok" : "fail",
      detail: mustFixCore.length === 0 ? "Đạt yêu cầu" : `${mustFixCore.length} chỗ cần chỉnh`,
    },
    {
      label: "Giải kiểm lại toàn bộ đáp án",
      status: mismatchedQ > 0 ? "fail" : totalQ > 0 && matchedQ === totalQ ? "ok" : "warn",
      detail: totalQ > 0 ? `${matchedQ}/${totalQ} câu khớp` : "Chưa có câu hỏi",
    },
    {
      label: "Tính toán tự động (SymPy)",
      status: mathFail > 0 ? "fail" : mathPass > 0 ? "ok" : "warn",
      detail: mathItems.length > 0 ? `${mathPass}/${mathItems.length} tầng đạt` : "Chưa áp dụng",
    },
    {
      label: "Cảnh báo cần giáo viên đối chiếu",
      status: reviewAlerts.length === 0 ? "ok" : "warn",
      detail: reviewAlerts.length === 0 ? "Không có" : `${reviewAlerts.length} chỗ cần xem kỹ`,
    },
  ];
}

function summarizeTeacherWarnings(warnings, reviewStatus) {
  const list = Array.isArray(warnings) ? warnings : [];
  const grouped = new Map();
  const extras = [];

  for (const raw of list) {
    const text = String(raw || "").trim();
    if (!text) continue;
    const match = text.match(/^([A-Z][A-Z0-9_]+)\s*:\s*/);
    if (match) {
      const code = match[1];
      if (!grouped.has(code)) {
        grouped.set(
          code,
          WARNING_CODE_MESSAGES[code] ||
            text.slice(match[0].length).trim() ||
            text,
        );
      }
      continue;
    }
    if (text.toLowerCase().includes("giáo án chưa qua đầy đủ kiểm định")) {
      continue;
    }
    if (!extras.includes(text)) {
      extras.push(text);
    }
  }

  const result = [...grouped.values(), ...extras];
  if (result.length === 0 && reviewStatus === "NEEDS_REVIEW") {
    return ["Giáo án đã sẵn sàng nhưng vẫn cần giáo viên soát nhanh trước khi lên lớp."];
  }
  return result.slice(0, 4);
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
        <span>Chẩn đoán năng lực đầu giờ (Bloom)</span>
        <small>Tùy chọn</small>
      </summary>
      <div className="diagnostic-body">
        <p className="muted-note">
          Sinh 4 câu khảo sát 5 phút đầu giờ rồi nhập <strong>số lượng học sinh</strong> (không nhập tên, mã hay số điện thoại) để tự tính tỷ lệ 3 nhóm và lỗ hổng kiến thức.
        </p>
        <button type="button" className="secondary-button" disabled={loadingQuiz} onClick={generateQuiz}>
          {loadingQuiz ? "Đang sinh câu chẩn đoán…" : "Sinh bộ câu hỏi chẩn đoán 5 phút"}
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
          <span className="picker-label">Nhập số học sinh theo số câu đúng → Tự tính % A / B / C</span>
          <div className="three-fields">
            <NumberField
              id="diag-low"
              name="diag_low"
              label="Mức A (đúng 0–1)"
              unit="HS"
              min={0}
              max={100}
              value={lowCount}
              onChange={(e) => setLowCount(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : 0)}
            />
            <NumberField
              id="diag-mid"
              name="diag_mid"
              label="Mức B (đúng 2–3)"
              unit="HS"
              min={0}
              max={100}
              value={midCount}
              onChange={(e) => setMidCount(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : 0)}
            />
            <NumberField
              id="diag-high"
              name="diag_high"
              label="Mức C (đúng cả 4)"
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
            {calibrating ? "Đang tính toán…" : "Áp dụng vào Hồ sơ lớp"}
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
  traceSteps,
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
  const advancedSummary = [
    `${profile.class_size} HS`,
    profile.equipment,
    currentLesson?.objectives?.length ? `MT ${selectedObjectives.length}/${currentLesson.objectives.length}` : "",
  ]
    .filter(Boolean)
    .join(" · ");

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
    clearMessage();
  }

  function applyDuration(minutes) {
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
      <div className="section-heading">
        <span className="heading-icon" aria-hidden="true">≡</span>
        <div>
          <h2 id="settings-title">Thiết lập tiết học</h2>
          <p>Chọn nhanh bài học và mức phân hóa, tinh chỉnh sâu khi cần.</p>
        </div>
      </div>
      <form id="plan-form" onSubmit={onGenerate}>
        <label htmlFor="lesson">Bài học / Ôn chương</label>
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

        <label htmlFor="duration" className="spaced-label">Thời lượng</label>
        <div className="duration-row">
          <div className="duration-presets" role="group" aria-label="Chọn nhanh thời lượng">
            {DURATION_PRESETS.map((minutes) => (
              <button
                key={minutes}
                type="button"
                className={`preset-pill${Number(profile.duration_min) === minutes ? " active" : ""}`}
                aria-pressed={Number(profile.duration_min) === minutes}
                onClick={() => applyDuration(minutes)}
              >
                {minutes}p
              </button>
            ))}
          </div>
          <div className="with-unit">
            <input
              id="duration"
              name="duration_min"
              type="number"
              min={30}
              max={120}
              value={profile.duration_min}
              onChange={change}
              required
            />
            <span>phút</span>
          </div>
        </div>

        <label className="spaced-label">
          Phân bố học sinh (A / B / C)
          <small className={ratio !== 100 ? "invalid" : undefined}>
            {activeDistPreset
              ? activeDistPreset.ratio
              : `Tùy chỉnh: ${profile.support_pct}/${profile.standard_pct}/${profile.extension_pct}%`}
          </small>
        </label>
        <div className="preset-grid" role="group" aria-label="Chọn nhanh phân bố học sinh">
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
                <strong>{preset.label}</strong>
                <span>{preset.ratio}</span>
              </button>
            );
          })}
        </div>

        <label htmlFor="natural-request" className="spaced-label">Yêu cầu riêng / Lỗ hổng cần ôn <small>Không bắt buộc</small></label>
        <textarea
          id="natural-request"
          rows={2}
          maxLength={600}
          value={naturalRequest}
          onChange={(event) => setNaturalRequest(event.target.value)}
          placeholder="Ví dụ: Nhiều HS hay nhầm dấu đỉnh, tăng bài tập thực tế cho nhóm Tiêu chuẩn"
        />
        <LiveMathPreview text={naturalRequest} />

        <button className="primary generate" type="submit" disabled={loading || generating}>
          <span aria-hidden="true">✧</span>{generating ? "Đang tạo giáo án…" : "Tạo giáo án"}<span className="button-arrow" aria-hidden="true">→</span>
        </button>
        {traceSteps.length > 0 && (
          <div className="trace-bar" aria-live="polite">
            {traceSteps.map((step) => (
              <span key={step.label} className={`trace-pill ${step.state}`}>{step.label}</span>
            ))}
          </div>
        )}
        <Feedback message={message} />

        <details className="diagnostic-box advanced-box">
          <summary>
            <span>Tùy chỉnh nâng cao</span>
            <small>{advancedSummary}</small>
          </summary>
          <div className="diagnostic-body">
            {currentLesson && currentLesson.objectives?.length > 0 && (
              <div className="objectives-picker">
                <span className="picker-label">Mục tiêu bài học ({selectedObjectives.length}/{currentLesson.objectives.length})</span>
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
            <div className="two-fields">
              <NumberField id="size" name="class_size" label="Sĩ số" unit="HS" min={1} max={100} value={profile.class_size} onChange={change} />
              <div>
                <label htmlFor="equipment">Thiết bị</label>
                <select name="equipment" id="equipment" value={profile.equipment} onChange={change}>
                  {equipmentOptions.map((option) => <option key={option}>{option}</option>)}
                </select>
              </div>
            </div>
            <fieldset className="distribution">
              <legend>Chỉnh tay tỷ lệ A / B / C <output className={ratio !== 100 ? "invalid" : undefined}>{ratio}%</output></legend>
              <div className="distribution-bar" aria-hidden="true">
                {groups.map(([id, key]) => <span key={id} hidden={Number(profile[key]) <= 0} style={{ flexGrow: Math.min(100, Math.max(0, Number(profile[key]))) }} />)}
              </div>
              <div className="three-fields">
                {groups.map(([id, key, label]) => (
                  <NumberField key={id} id={id} name={key} label={label} unit="%" min={0} max={100} value={profile[key]} onChange={change} indicator />
                ))}
              </div>
            </fieldset>
            <div>
              <label htmlFor="learning-gap">Kiến thức cần ôn <small>Tự điền từ Chẩn đoán</small></label>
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

function ChatEditBar({ plan, onPlanUpdated }) {
  const [text, setText] = useState("");
  const [targetActivityId, setTargetActivityId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [pendingReplan, setPendingReplan] = useState(null);

  async function runEdit(confirmReplan = false) {
    const trimmed = (confirmReplan ? pendingReplan?.text : text)?.trim();
    if (!trimmed || !plan) return;
    setSubmitting(true);
    setFeedback(null);
    try {
      const payload = {
        text: trimmed,
        ...(targetActivityId ? { activity_id: targetActivityId } : {}),
        confirm_replan: confirmReplan,
      };
      const result = await api(`/api/plans/${plan.id}/chat-edit`, "POST", payload);
      if (result.requires_confirmation) {
        setPendingReplan({ text: trimmed, message: result.message });
        return;
      }
      setPendingReplan(null);
      if (result.plan) {
        setText("");
        onPlanUpdated(result.plan, result.activity_id || null, result.message);
      }
      setFeedback({ text: result.message, error: result.action === "clarify" });
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="chat-edit-box">
      <div className="chat-edit-head">
        <strong>Chỉnh sửa nhanh qua câu lệnh</strong>
        <select
          aria-label="Phạm vi chỉnh sửa"
          value={targetActivityId}
          onChange={(e) => setTargetActivityId(e.target.value)}
        >
          <option value="">Tự động định tuyến (cục bộ / toàn cục)</option>
          {plan.activities.map((act) => (
            <option key={act.id} value={act.id}>Chỉ sửa: {act.phase}</option>
          ))}
        </select>
      </div>
      <form
        className="question-form"
        onSubmit={(event) => {
          event.preventDefault();
          runEdit(false);
        }}
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Ví dụ: Thêm ví dụ trực quan cho nhóm Hỗ trợ ở phần luyện tập..."
          maxLength={600}
          required
        />
        <button type="submit" className="primary" disabled={submitting}>
          {submitting ? "Đang xử lý…" : "Áp dụng"}
        </button>
      </form>
      <LiveMathPreview text={text} />
      {pendingReplan && (
        <div className="replan-confirm" role="alert">
          <p>{pendingReplan.message}</p>
          <div className="edit-actions">
            <button type="button" className="primary" disabled={submitting} onClick={() => runEdit(true)}>
              Xác nhận tái lập toàn cục
            </button>
            <button type="button" className="secondary-button" disabled={submitting} onClick={() => setPendingReplan(null)}>
              Hủy
            </button>
          </div>
        </div>
      )}
      <Feedback message={feedback} />
    </div>
  );
}

function ExportPreviewModal({ plan, initialEdition = "teacher", onClose }) {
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
              {plan?.review_status && (
                <span className={`status-badge status-${plan.review_status.toLowerCase()}`}>
                  {statusLabels[plan.review_status] || plan.review_status}
                </span>
              )}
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
        ) : plan?.review_status === "NEEDS_REVIEW" ? (
          <p className="export-preview-note warn">
            Giáo án còn mục cần rà soát — hãy kiểm tra kỹ trong bản xem trước trước khi tải về.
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

function Preview({ plan, snapshot, runLog, lineageCount, tab, setTab, onSave, onChatUpdated, openActivity, loadError, previewRef, onOpenSource }) {
  const [exportPreviewEdition, setExportPreviewEdition] = useState(null);
  const [jumpTarget, setJumpTarget] = useState(null);

  useEffect(() => {
    if (!jumpTarget?.anchor || tab !== jumpTarget.tab) return undefined;
    const timer = window.setTimeout(() => {
      const container = previewRef?.current || document;
      const el = container.querySelector(`[data-check-anchor="${jumpTarget.anchor}"]`);
      if (!el) return;
      if (el.tagName === "DETAILS") el.open = true;
      el.scrollIntoView({ behavior: "smooth", block: "center" });
      el.classList.add("check-highlight");
      window.setTimeout(() => el.classList.remove("check-highlight"), 2200);
    }, 80);
    return () => window.clearTimeout(timer);
  }, [jumpTarget, tab, previewRef]);

  function handleJumpToCheck(target) {
    if (!target?.targetTab) return;
    setTab(target.targetTab);
    setJumpTarget({
      tab: target.targetTab,
      activityId: target.targetActivityId || null,
      anchor: target.targetAnchor || null,
      nonce: Date.now(),
    });
  }
  const structuredTiers = useMemo(() => {
    if (!plan) return [];
    const list = [];
    for (const act of plan.activities || []) {
      for (const task of act.tiers || []) {
        list.push({ activity: act, task });
      }
    }
    return list;
  }, [plan]);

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
  const planId = plan?.id;
  useEffect(() => {
    setBloomInfo(null);
    if (!planId || tab !== "objectives") return undefined;
    let active = true;
    api(`/api/plans/${encodeURIComponent(planId)}/bloom`)
      .then((data) => active && setBloomInfo(data))
      .catch((error) => active && setBloomInfo({ note: error.message }));
    return () => {
      active = false;
    };
  }, [planId, tab]);

  const mathSummary = useMemo(() => {
    const items = snapshot?.math_results || [];
    if (items.length === 0) return null;
    const passCount = items.filter((item) => item.status === "PASS").length;
    const failCount = items.filter((item) => item.status === "FAIL" || item.status === "ERROR").length;
    return { total: items.length, passCount, failCount };
  }, [snapshot]);

  const auditIssues = useMemo(() => {
    const combined = [...(snapshot?.hard_issues || []), ...(snapshot?.review?.issues || [])];
    const seen = new Set();
    const unique = [];
    for (const issue of combined) {
      const key = `${issue.code || ""}|${issue.activity_id || ""}|${issue.field_path || ""}`;
      if (seen.has(key)) continue;
      seen.add(key);
      unique.push(issue);
    }
    return unique;
  }, [snapshot]);

  const teacherWarnings = useMemo(
    () => summarizeTeacherWarnings(plan?.warnings, plan?.review_status),
    [plan?.warnings, plan?.review_status],
  );

  const hasAuditData = Boolean(
    snapshot?.review || snapshot?.math_results?.length || auditIssues.length || runLog,
  );

  const questionCheckRows = useMemo(
    () => (hasAuditData ? buildQuestionCheckRows(plan, snapshot) : []),
    [plan, snapshot, hasAuditData],
  );

  const teacherCheckItems = useMemo(
    () => (hasAuditData ? buildTeacherCheckItems(plan, snapshot, auditIssues) : []),
    [plan, snapshot, auditIssues, hasAuditData],
  );

  const verificationGates = useMemo(
    () => (hasAuditData ? buildVerificationGates(plan, snapshot, questionCheckRows, teacherCheckItems) : []),
    [plan, snapshot, questionCheckRows, teacherCheckItems, hasAuditData],
  );

  const bannerLines = useMemo(() => {
    if (teacherCheckItems.length > 0) {
      return teacherCheckItems.slice(0, 3).map((item) => ({
        location: item.location.replace(/ — .*$/, ""),
        text: `${item.title} — ${item.action}`,
      }));
    }
    return teacherWarnings.map((text) => ({ location: "", text }));
  }, [teacherCheckItems, teacherWarnings]);

  return (
    <section className="card preview" aria-labelledby="preview-title" ref={previewRef}>
      <header className="preview-header">
        <div className="preview-top">
          <div className="badge-row">
            <span className="version">{plan?.version ? `Phiên bản v${plan.version}` : plan ? "Giáo án mẫu" : "Toán 10"}</span>
            {plan?.review_status && (
              <span className={`status-badge status-${plan.review_status.toLowerCase()}`}>
                {statusLabels[plan.review_status] || plan.review_status}
              </span>
            )}
          </div>
          {plan && (
            <div className="export-group">
              <button
                type="button"
                className="download primary-download"
                onClick={() => setExportPreviewEdition("teacher")}
              >
                <span aria-hidden="true">◫</span> Xem trước &amp; Tải
              </button>
              <button
                type="button"
                className="download"
                onClick={() => setExportPreviewEdition("student")}
              >
                <span aria-hidden="true">▤</span> Xem Phiếu HS
              </button>
            </div>
          )}
        </div>
        <h2 id="preview-title">{plan?.title ? <MathText text={String(plan.title).normalize("NFC")} /> : "Xem trước giáo án"}</h2>
        <p>{plan?.source || loadError || "Đang tải giáo án mẫu…"}</p>
        {plan && (
          <div className="preview-meta" id="preview-meta">
            <span><span aria-hidden="true">◷</span>{plan.profile.duration_min} phút{plan.buffer_min ? ` (gồm ${plan.buffer_min}p đệm)` : ""}</span>
            <span><span aria-hidden="true">♙</span>{plan.profile.class_size} học sinh</span>
            <span><span aria-hidden="true">▤</span>{plan.activities.length} hoạt động</span>
            <span><span aria-hidden="true">◎</span>{allSources.length} nguồn SGK</span>
          </div>
        )}
        {plan && (snapshot?.review || mathSummary || runLog) && (
          <div className="telemetry-strip">
            {runLog?.model && <span className="telemetry-chip">Model: {runLog.model}</span>}
            {runLog?.latency_ms > 0 && <span className="telemetry-chip">Thời gian: {(runLog.latency_ms / 1000).toFixed(1)}s</span>}
            {runLog?.token_usage?.total_tokens > 0 && <span className="telemetry-chip">Tokens: {runLog.token_usage.total_tokens}</span>}
            {snapshot?.review && (
              <span className="telemetry-chip">Critic: {Math.round(snapshot.review.quality_score)}/100</span>
            )}
            {mathSummary && (
              <span className={`telemetry-chip ${mathSummary.failCount > 0 ? "warn" : "ok"}`}>
                SymPy: {mathSummary.passCount}/{mathSummary.total} PASS
              </span>
            )}
            {lineageCount > 1 && <span className="telemetry-chip">Chuỗi: {lineageCount} phiên bản</span>}
          </div>
        )}
        {plan && bannerLines.length > 0 && (
          <div className="warning-banner" role="alert">
            <div className="warning-banner-head">
              <strong>Lưu ý trước khi lên lớp:</strong>
              {tab !== "audit" && (
                <button
                  type="button"
                  className="warning-link"
                  onClick={() => {
                    setTab("audit");
                    window.requestAnimationFrame(() => {
                      previewRef?.current?.querySelector(".preview-nav")?.scrollIntoView({ behavior: "smooth", block: "start" });
                    });
                  }}
                >
                  Xem danh sách cần kiểm tra →
                </button>
              )}
            </div>
            <ul>
              {bannerLines.map((item, idx) => (
                <li key={idx}>
                  {item.location ? <><strong>{item.location}:</strong> </> : null}
                  <MathText text={item.text} />
                </li>
              ))}
            </ul>
          </div>
        )}
      </header>

      <nav className="preview-nav" aria-label="Nội dung giáo án">
        {Object.entries(previewTabs).map(([key, label]) => (
          <button key={key} type="button" aria-pressed={tab === key} onClick={() => setTab(key)}>{label}</button>
        ))}
      </nav>

      <div className="preview-content" aria-live="polite">
        {plan && tab === "activities" && (
          <>
            {plan.activities.map((activity, index) => (
              <Activity
                key={`${plan.id}-${activity.id}`}
                activity={activity}
                index={index}
                planId={plan.id}
                onSave={onSave}
                onOpenSource={onOpenSource}
                initiallyOpen={openActivity === activity.id || (jumpTarget?.tab === "activities" && jumpTarget?.activityId === activity.id)}
                jumpNonce={jumpTarget?.activityId === activity.id ? jumpTarget.nonce : 0}
              />
            ))}
            <ChatEditBar plan={plan} onPlanUpdated={onChatUpdated} />
          </>
        )}

        {plan && tab === "objectives" && (
          <div className="objectives-panel" data-check-anchor="objectives-section">
            <h3>Mục tiêu bài học</h3>
            <ul className="learning-content">
              {plan.objectives.map((item) => <li key={item}><MathText text={item} /></li>)}
            </ul>
            {plan.shared_core_task && (
              <div className="info-box">
                <strong>Nhiệm vụ trọng tâm chung (Shared Core)</strong>
                <p><MathText text={plan.shared_core_task} /></p>
              </div>
            )}

            <h3>Ma trận mục tiêu × Thang đo Bloom (2001)</h3>
            <div className="table-scroll">
              <table className="bloom-table">
                <thead>
                  <tr>
                    <th>Mục tiêu</th>
                    <th>Mức nhận thức</th>
                    <th>Bậc Bloom</th>
                    <th>Hoạt động / Tầng</th>
                  </tr>
                </thead>
                <tbody>
                  {(bloomInfo?.matrix || []).map((row) => (
                    <tr key={row.objective}>
                      <td><MathText text={row.objective} /></td>
                      <td>{row.moet_level}</td>
                      <td><span className={`bloom-badge bloom-${row.bloom_level || "apply"}`}>{row.bloom_label}</span></td>
                      <td>{row.activities_or_tiers}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {bloomInfo?.note && <p className="muted-note">{bloomInfo.note}</p>}

            <h3>Rubric đánh giá nhanh theo 3 mức</h3>
            <div className="table-scroll">
              <table className="bloom-table">
                <thead>
                  <tr>
                    <th>Mức độ</th>
                    <th>Bậc Bloom</th>
                    <th>Tiêu chí đạt</th>
                  </tr>
                </thead>
                <tbody>
                  {(bloomInfo?.rubric || []).map((row) => (
                    <tr key={row.level}>
                      <td><strong>{row.level}</strong></td>
                      <td>{row.bloom_range}</td>
                      <td>{row.criteria}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {plan.pivot_rules?.length > 0 && (
              <div data-check-anchor="pivot-section">
                <h3>Phương án điều phối linh hoạt (Live Pivot)</h3>
                <ul className="learning-content">
                  {plan.pivot_rules.map((rule) => <li key={rule}><MathText text={rule} /></li>)}
                </ul>
              </div>
            )}
          </div>
        )}

        {plan && tab === "worksheet" && (
          <>
            {structuredTiers.length > 0 ? (
              <div className="tier-grid">
                {structuredTiers.map(({ activity, task }, idx) => {
                  const [code, label] = tierMeta[task.tier] || ["?", task.tier];
                  const bloomKey = resolveTaskBloom(task);
                  const bloomInfo = bloomMeta[bloomKey] || bloomMeta.understand;
                  return (
                    <article
                      key={`${activity.id}-${task.tier}-${idx}`}
                      className={`tier-card tier-${task.tier}`}
                      data-check-anchor={`tier-${task.tier}`}
                    >
                      <header>
                        <div className="badge-row">
                          <span className="tier-badge">Mức {code} — {label}</span>
                          <span className={`bloom-badge bloom-${bloomKey}`}>{bloomInfo.badge}</span>
                        </div>
                        <small><MathText text={activity.title} /></small>
                      </header>
                      <p className="tier-task"><MathText text={task.task} /></p>
                      {task.hints?.length > 0 && (
                        <div className="tier-hints">
                          <strong>Gợi ý:</strong>
                          <ul>
                            {task.hints.map((hint) => <li key={hint}><MathText text={hint} /></li>)}
                          </ul>
                        </div>
                      )}
                      {task.expected_product && (
                        <p className="tier-product"><strong>Sản phẩm dự kiến:</strong> <MathText text={task.expected_product} /></p>
                      )}
                    </article>
                  );
                })}
              </div>
            ) : (
              <ul className="learning-content">
                {plan.worksheet.map((item) => <li key={item}><MathText text={item} /></li>)}
              </ul>
            )}

            {plan.exit_ticket?.length > 0 && (
              <div className="exit-ticket-box" data-check-anchor="exit-section">
                <h3>Phiếu kiểm tra nhanh cuối giờ (Exit Ticket · 3–5 phút)</h3>
                <div className="diag-quiz-list">
                  {plan.exit_ticket.map((item, idx) => {
                    const b = bloomMeta[item.bloom_level] || bloomMeta.understand;
                    const eid = item.id || `ET${idx + 1}`;
                    return (
                      <article key={eid} className="diag-question" data-check-anchor={`exit-${eid}`}>
                        <div className="diag-q-head">
                          <strong>{item.id || `ET${idx + 1}`}</strong>
                          <span className={`bloom-badge bloom-${item.bloom_level || "understand"}`}>{b.badge}</span>
                        </div>
                        <p><MathText text={item.question} /></p>
                        {item.options?.length > 0 && (
                          <ul>
                            {item.options.map((opt, optIdx) => (
                              <li key={optIdx}><MathText text={opt} /></li>
                            ))}
                          </ul>
                        )}
                      </article>
                    );
                  })}
                </div>
              </div>
            )}

            <details className="answer">
              <summary>Xem đáp án dành cho giáo viên (ẩn khỏi Phiếu học sinh)</summary>
              <p><MathText text={plan.answer} /></p>
              {structuredTiers.length > 0 && (
                <div className="tier-answers">
                  {structuredTiers.map(({ task }, idx) => {
                    const [code, label] = tierMeta[task.tier] || ["?", task.tier];
                    return (
                      <p key={`ans-${task.tier}-${idx}`}>
                        <strong>Mức {code} ({label}):</strong> <MathText text={task.answer} />
                      </p>
                    );
                  })}
                </div>
              )}
              {plan.exit_ticket?.length > 0 && (
                <div className="tier-answers">
                  <strong>Đáp án Exit Ticket:</strong>
                  {plan.exit_ticket.map((item, idx) => (
                    <p key={`et-ans-${item.id || idx}`}>
                      <strong>{item.id || `ET${idx + 1}`}:</strong> <MathText text={item.answer} />
                    </p>
                  ))}
                </div>
              )}
            </details>
          </>
        )}

        {plan && tab === "sources" && (
          <div className="sources-panel">
            <p className="muted-note">Nhấn vào từng mã nguồn để mở trực tiếp đoạn văn bản gốc và số trang in từ SGK Toán 10 KNTT.</p>
            {allSources.length === 0 ? (
              <p className="muted-note">Phiên bản demo rút gọn chưa gắn mã chunk. Hãy tạo giáo án từ bất kỳ bài nào ở cột bên trái để xem đầy đủ nguồn SGK.</p>
            ) : (
              <div className="source-chips large">
                {allSources.map((cid) => (
                  <button key={cid} type="button" className="source-chip" onClick={() => onOpenSource(cid)}>
                    {cid} → Xem trực tiếp
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {plan && tab === "audit" && (
          <div className="audit-panel">
            {!hasAuditData ? (
              <p className="muted-note">
                Giáo án hiện tại chưa chạy qua quy trình kiểm định tự động (hoặc đang xem bản mẫu offline). Hãy bấm <strong>Tạo giáo án</strong> khi có kết nối AI để xem rõ chỗ nào cần kiểm tra lại trước khi lên lớp.
              </p>
            ) : (
              (() => {
                const mustFixCount = teacherCheckItems.filter((it) => it.level === "must_fix").length;
                const shouldCheckCount = teacherCheckItems.filter((it) => it.level === "should_check").length;
                const quickLookCount = teacherCheckItems.filter((it) => it.level === "quick_look").length;
                const bannerTone = mustFixCount > 0 ? "danger" : plan.review_status === "VERIFIED" && shouldCheckCount === 0 ? "ok" : "warn";
                let headline = "Giáo án đã qua kiểm tra tự động — bạn có thể xem trước bản in và tải về.";
                if (mustFixCount > 0) {
                  headline = `Phát hiện ${mustFixCount} chỗ cần sửa trước khi dạy — xem danh sách ngay bên dưới.`;
                } else if (shouldCheckCount > 0) {
                  headline = `Chưa có lỗi chặn, nhưng có ${shouldCheckCount} chỗ nên kiểm tra kỹ trước khi in phát phiếu.`;
                } else if (quickLookCount > 0) {
                  headline = `Các câu định lượng đã khớp — còn ${quickLookCount} câu lý thuyết / lưu ý nhỏ nên soát nhanh.`;
                }

                return (
                  <>
                    <div className={`audit-summary-banner ${bannerTone}`}>
                      <div className="audit-summary-head">
                        <strong>{statusLabels[plan.review_status] || plan.review_status}</strong>
                        <p>{headline}</p>
                      </div>
                      <div className="gate-pills">
                        {verificationGates.map((gate) => (
                          <div key={gate.label} className={`gate-pill gate-${gate.status}`}>
                            <span aria-hidden="true">
                              {gate.status === "ok" ? "✓" : gate.status === "fail" ? "✕" : "!"}
                            </span>
                            <div>
                              <strong>{gate.label}</strong>
                              <small>{gate.detail}</small>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>

                    <div className="audit-section">
                      <h3>Cần kiểm tra lại ở đâu?</h3>
                      {teacherCheckItems.length === 0 ? (
                        <div className="check-empty">
                          Không phát hiện mục nào bất thường — bạn chỉ cần lướt nhanh giáo án trước khi in.
                        </div>
                      ) : (
                        <ul className="check-card-list">
                          {teacherCheckItems.map((item) => {
                            const meta = CHECK_LEVEL_META[item.level] || CHECK_LEVEL_META.quick_look;
                            return (
                              <li key={item.id} className={`check-card ${meta.className}`}>
                                <div className="check-card-top">
                                  <span className={`check-level-badge ${meta.className}`}>{meta.label}</span>
                                  <span className="check-location">{item.location}</span>
                                </div>
                                <strong className="check-title">{item.title}</strong>
                                <p className="check-action">{item.action}</p>
                                <div className="check-card-foot">
                                  <button
                                    type="button"
                                    className="check-action-btn"
                                    onClick={() => handleJumpToCheck(item)}
                                  >
                                    {item.jumpLabel}
                                  </button>
                                </div>
                              </li>
                            );
                          })}
                        </ul>
                      )}
                    </div>

                    {questionCheckRows.length > 0 && (
                      <div className="audit-section">
                        <h3>Tình trạng kiểm tra từng câu bài tập</h3>
                        <div className="table-scroll">
                          <table className="bloom-table check-table">
                            <thead>
                              <tr>
                                <th>Vị trí &amp; câu hỏi</th>
                                <th>Giải kiểm lại đáp án</th>
                                <th>Tính tự động (SymPy)</th>
                                <th>Cần làm gì</th>
                              </tr>
                            </thead>
                            <tbody>
                              {questionCheckRows.map((row) => (
                                <tr key={row.id}>
                                  <td>
                                    <strong>{row.label}</strong>
                                    {row.excerpt && (
                                      <div className="check-excerpt"><MathText text={row.excerpt} /></div>
                                    )}
                                  </td>
                                  <td>
                                    {row.answerStatus === "match" ? (
                                      <span className="check-pill pass">Khớp đáp án ✓</span>
                                    ) : row.answerStatus === "mismatch" ? (
                                      <span className="check-pill fail">Có sai lệch ✕</span>
                                    ) : (
                                      <span className="check-pill warn">Chưa kiểm lại</span>
                                    )}
                                  </td>
                                  <td>
                                    {row.sympyStatus === "PASS" ? (
                                      <span className="check-pill pass">Đúng ✓</span>
                                    ) : row.sympyStatus === "FAIL" ? (
                                      <span className="check-pill fail">Sai ✕</span>
                                    ) : row.sympyStatus === "ERROR" ? (
                                      <span className="check-pill warn">Không tính được</span>
                                    ) : row.sympyStatus === "UNSUPPORTED" ? (
                                      <span className="check-pill muted">Chưa hỗ trợ tự động</span>
                                    ) : (
                                      <span className="check-pill muted">—</span>
                                    )}
                                  </td>
                                  <td>
                                    <button
                                      type="button"
                                      className={`check-row-link tone-${row.actionTone}`}
                                      onClick={() => handleJumpToCheck({ targetTab: row.targetTab, targetAnchor: row.targetAnchor })}
                                    >
                                      {row.actionText} →
                                    </button>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}

                    {snapshot?.review?.perspective_notes && Object.keys(snapshot.review.perspective_notes).length > 0 && (
                      <div className="audit-section">
                        <h3>Nhận xét sư phạm theo 4 góc nhìn</h3>
                        <div className="perspective-grid">
                          {Object.entries(snapshot.review.perspective_notes).map(([roleKey, note]) => (
                            <article key={roleKey} className="audit-card">
                              <strong>{perspectiveLabels[roleKey] || roleKey}</strong>
                              <p><MathText text={note} /></p>
                            </article>
                          ))}
                        </div>
                      </div>
                    )}

                    <details className="tech-details">
                      <summary>Thông số kỹ thuật (mã kiểm định, điểm Critic, tokens — dành cho kiểm thử)</summary>
                      <div className="tech-details-body">
                        <div className="audit-grid">
                          <div className="audit-kpi">
                            <small>Điểm Critic</small>
                            <strong>{snapshot?.review ? `${Math.round(snapshot.review.quality_score)}/100` : "—"}</strong>
                          </div>
                          <div className="audit-kpi">
                            <small>Lỗi chặn</small>
                            <strong>{snapshot?.review ? snapshot.review.blocking_count : auditIssues.filter((i) => i.severity === "critical").length}</strong>
                          </div>
                          <div className="audit-kpi">
                            <small>Phiên bản / Tokens</small>
                            <strong>
                              v{plan.version}
                              {runLog?.token_usage?.total_tokens ? ` · ${runLog.token_usage.total_tokens} tok` : ""}
                            </strong>
                          </div>
                          <div className="audit-kpi">
                            <small>Model / Thời gian</small>
                            <strong>
                              {runLog?.model || "—"}
                              {runLog?.latency_ms ? ` · ${(runLog.latency_ms / 1000).toFixed(1)}s` : ""}
                            </strong>
                          </div>
                        </div>

                        {auditIssues.length > 0 && (
                          <ul className="issue-list">
                            {auditIssues.map((issue, idx) => (
                              <li key={`${issue.code}-${idx}`} className="issue-row">
                                <div className="math-head">
                                  <span className={`severity-pill severity-${issue.severity}`}>
                                    {severityLabels[issue.severity] || issue.severity}
                                  </span>
                                  <strong>{issue.code}</strong>
                                  {issue.activity_id && <small>activity_id: {issue.activity_id}</small>}
                                  {issue.field_path && <small>field: {issue.field_path}</small>}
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
                );
              })()
            )}
          </div>
        )}
      </div>
      {plan && exportPreviewEdition && (
        <ExportPreviewModal
          plan={plan}
          initialEdition={exportPreviewEdition}
          onClose={() => setExportPreviewEdition(null)}
        />
      )}
    </section>
  );
}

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
  const [traceSteps, setTraceSteps] = useState([]);
  const [activeSnapshot, setActiveSnapshot] = useState(null);
  const [activeRunLog, setActiveRunLog] = useState(null);
  const [lineageCount, setLineageCount] = useState(0);
  const previewRef = useRef(null);

  useEffect(() => {
    const found = syllabus.find((item) => item.lesson_id === selectedLessonId);
    if (found) {
      setSelectedObjectives(found.objectives.map((o) => o.text));
    }
  }, [syllabus, selectedLessonId]);

  async function refreshTelemetry(targetPlanId) {
    if (!targetPlanId || targetPlanId === "sample") {
      setActiveSnapshot(null);
      setActiveRunLog(null);
      setLineageCount(0);
      return null;
    }
    let snapshot = null;
    const [versionsRes, logsRes] = await Promise.allSettled([
      api(`/api/plans/${encodeURIComponent(targetPlanId)}/versions`),
      api(`/api/sessions/run-logs?plan_id=${encodeURIComponent(targetPlanId)}`),
    ]);
    if (versionsRes.status === "fulfilled" && Array.isArray(versionsRes.value)) {
      const matched = versionsRes.value.find((snap) => snap?.plan?.id === targetPlanId) || versionsRes.value[0] || null;
      setActiveSnapshot(matched);
      setLineageCount(versionsRes.value.length);
      snapshot = matched;
    }
    if (logsRes.status === "fulfilled" && Array.isArray(logsRes.value)) {
      setActiveRunLog(logsRes.value[0] || null);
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
    const stages = ["Scoped RAG", "Curriculum", "Designer", "Validators & SymPy", "Critic & Patch"];
    const makeSteps = (activeIdx) =>
      // The server reports no progress, so highlight the expected step without ticking anything off.
      stages.map((label, idx) => ({ label, state: idx === activeIdx ? "active" : "pending" }));

    setGenerating(true);
    setMessage(null);
    let stageIdx = 0;
    setTraceSteps(makeSteps(stageIdx));
    const timer = window.setInterval(() => {
      stageIdx = Math.min(stageIdx + 1, stages.length - 1);
      setTraceSteps(makeSteps(stageIdx));
    }, 2800);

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
      window.clearInterval(timer);
      setTraceSteps([
        // A Critic review only exists when the whole pipeline ran.
        ...(snapshot?.review
          ? stages.map((label) => ({ label: `${label} ✓`, state: "done" }))
          : [{ label: "Chưa qua đủ các bước AI", state: "active" }]),
        {
          label: `v${saved.version} · ${statusLabels[saved.review_status] || saved.review_status}`,
          state: saved.review_status === "NEEDS_REVIEW" ? "active" : "done",
        },
      ]);
      setMessage({ text: `Đã tạo giáo án ${saved.lesson_id || ""} — phiên bản v${saved.version}.` });
      onConnected();
      if (window.matchMedia("(max-width: 700px)").matches) {
        previewRef.current?.scrollIntoView({ block: "start" });
      }
    } catch (error) {
      setTraceSteps([]);
      setMessage({ text: error.message, error: true });
    } finally {
      window.clearInterval(timer);
      setGenerating(false);
    }
  }

  function saveEdit(saved, activityId) {
    setEdited({ planId: saved.id, activityId });
    setPlan(saved);
    refreshTelemetry(saved.id);
    setMessage({ text: `Đã lưu phiên bản v${saved.version}.` });
  }

  function handleChatUpdated(saved, activityId, infoMsg) {
    setEdited({ planId: saved.id, activityId });
    setPlan(saved);
    refreshTelemetry(saved.id);
    setMessage({ text: infoMsg || `Đã lưu phiên bản v${saved.version}.` });
  }

  return (
    <section id="workspace" className="view" aria-labelledby="workspace-title" hidden={!visible}>
      <div className="hero">
        <div className="hero-copy">
          <span className="hero-context"><span aria-hidden="true" /> TOÁN 10 · TẬP 1 &amp; TẬP 2</span>
          <h1 id="workspace-title">Soạn giáo án<br />phân hóa<span>.</span></h1>
          <p>Hỗ trợ 16 bài chính &amp; 6 mục ôn chương Toán 10 KNTT với phiếu 3 mức và xuất DOCX tách bản.</p>
        </div>
        <Parabola />
      </div>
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
          traceSteps={traceSteps}
          onGenerate={generate}
          message={message}
          clearMessage={() => setMessage(null)}
        />
        <Preview
          plan={plan}
          snapshot={activeSnapshot}
          runLog={activeRunLog}
          lineageCount={lineageCount}
          tab={tab}
          setTab={setTab}
          onSave={saveEdit}
          onChatUpdated={handleChatUpdated}
          previewRef={previewRef}
          openActivity={edited?.planId === plan?.id ? edited?.activityId : null}
          loadError={loadError}
          onOpenSource={onOpenSource}
        />
      </div>
    </section>
  );
}
