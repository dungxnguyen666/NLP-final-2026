const SOURCE_KINDS = {
  DEF: "Định nghĩa", THM: "Định lí", EX: "Ví dụ", EXR: "Bài tập", ACT: "Hoạt động", FIG: "Hình", TBL: "Bảng", REV: "Ôn tập",
};

// "T2_B16_DEF01" → "Định nghĩa 1"
export function sourceLabel(chunkId) {
  const match = /_([A-Z]+)(\d+)$/.exec(chunkId);
  return match && SOURCE_KINDS[match[1]] ? `${SOURCE_KINDS[match[1]]} ${Number(match[2])}` : chunkId;
}

// "B16" → "Bài 16"; "C06_REV" → "Ôn tập chương"
export function lessonLabel(lessonId) {
  return /^B\d+$/.test(lessonId) ? `Bài ${Number(lessonId.slice(1))}` : "Ôn tập chương";
}
