export async function api(path, method = "GET", body) {
  let response;
  try {
    response = await fetch(path, {
      method,
      ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    });
  } catch {
    throw new Error("Chưa kết nối được với máy chủ. Hãy kiểm tra backend và thử lại.");
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    if (typeof problem.detail === "string") throw new Error(problem.detail);
    if (response.status === 422) throw new Error("Dữ liệu chưa hợp lệ. Hãy kiểm tra lại các trường vừa nhập.");
    throw new Error("Máy chủ chưa xử lý được yêu cầu. Hãy thử lại.");
  }
  return response.json();
}

export function exportUrl(planId, fmt = "docx", includeAnswers = true, inline = false) {
  const params = new URLSearchParams({
    fmt,
    include_answers: includeAnswers ? "true" : "false",
  });
  if (inline) params.set("inline", "true");
  return `/api/plans/${encodeURIComponent(planId)}/export?${params.toString()}`;
}
