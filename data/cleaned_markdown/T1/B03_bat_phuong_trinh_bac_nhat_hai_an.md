---
edition: "Toán 10 - Kết nối tri thức với cuộc sống (Tập 1)"
volume: 1
chapter: "II"
lesson_id: "B03"
lesson_order: 3
title: "Bất phương trình bậc nhất hai ẩn"
review_state: "confirmed"
---

## [T1_B03_DEF01] block_type=definition | printed_page=23 | pdf_page_index=23
Bất phương trình bậc nhất hai ẩn $x, y$ có dạng tổng quát là $ax + by \le c$ (hoặc $ax + by \ge c$, $ax + by < c$, $ax + by > c$), trong đó $a, b, c$ là những số thực đã cho, $a$ và $b$ không đồng thời bằng $0$, $x$ và $y$ là các ẩn số. Cặp số $(x_0; y_0)$ được gọi là một nghiệm của bất phương trình bậc nhất hai ẩn $ax + by \le c$ nếu bất đẳng thức $ax_0 + by_0 \le c$ đúng. Nhận xét: Bất phương trình bậc nhất hai ẩn luôn có vô số nghiệm.

## [T1_B03_THM01] block_type=theorem | printed_page=24 | pdf_page_index=24 | linked=T1_B03_DEF01
Trong mặt phẳng tọa độ $Oxy$, tập hợp các điểm có tọa độ là nghiệm của bất phương trình $ax + by \le c$ gọi là miền nghiệm của bất phương trình đó. Quy tắc biểu diễn miền nghiệm của bất phương trình bậc nhất hai ẩn $ax + by \le c$: Bước 1 — Vẽ đường thẳng bờ $d: ax + by = c$ trên mặt phẳng tọa độ $Oxy$. Bước 2 — Lấy một điểm $M_0(x_0; y_0)$ không thuộc $d$ (nếu $c \ne 0$, thường chọn $M_0$ là gốc tọa độ $O(0; 0)$; nếu $c = 0$, thường chọn $M_0(1; 0)$ hoặc $(0; 1)$). Bước 3 — Tính $ax_0 + by_0$ và so sánh với $c$: nếu $ax_0 + by_0 < c$ thì nửa mặt phẳng bờ $d$ chứa $M_0$ (kể cả bờ $d$) là miền nghiệm; nếu $ax_0 + by_0 > c$ thì nửa mặt phẳng bờ $d$ không chứa $M_0$ (kể cả bờ $d$) là miền nghiệm (thường gạch bỏ phần không phải miền nghiệm). Chú ý: Miền nghiệm của bất phương trình $ax + by < c$ (hoặc $ax + by > c$) là miền nghiệm của $ax + by \le c$ (tương ứng $ax + by \ge c$) bỏ đi đường thẳng bờ $d: ax + by = c$, và đường thẳng bờ $d$ được biểu diễn bằng nét đứt.

## [T1_B03_FIG01] block_type=figure | printed_page=24 | pdf_page_index=24 | assets=T1_B03_FIG01_half_plane.png | linked=T1_B03_THM01
Hình minh họa miền nghiệm của bất phương trình $2x + y \le 4$ trên mặt phẳng tọa độ $Oxy$: đường thẳng bờ $d: 2x + y = 4$ đi qua hai điểm $(0; 4)$ và $(2; 0)$ được vẽ nét liền; thử gốc tọa độ $O(0; 0)$ (và điểm $M(1; 1)$) cho $2\cdot 0 + 0 = 0 < 4$, nên miền nghiệm là nửa mặt phẳng bờ $d$ chứa $O(0; 0)$ kể cả bờ $d$ (miền không bị gạch), còn nửa mặt phẳng $2x + y > 4$ bị gạch bỏ.

## [T1_B03_EX01] block_type=worked_example | printed_page=23 | pdf_page_index=23 | linked=T1_B03_DEF01
Ví dụ 2 (SGK tr. 23): Cho bất phương trình bậc nhất hai ẩn $x + 2y > 5$. Kiểm tra cặp số a) $(3; 4)$ và b) $(0; -1)$. Giải: a) Vì $3 + 2\cdot 4 = 11 > 5$ nên cặp số $(3; 4)$ là một nghiệm của bất phương trình đã cho. b) Vì $0 + 2\cdot(-1) = -2 < 5$ nên cặp số $(0; -1)$ không phải là một nghiệm của bất phương trình đã cho.

## [T1_B03_EX02] block_type=worked_example | printed_page=24 | pdf_page_index=24 | linked=T1_B03_THM01,T1_B03_FIG01
Ví dụ 3 và Ví dụ 4 (SGK tr. 24): (1) Biểu diễn miền nghiệm của $x + y \ge 100$: vẽ đường thẳng $d: x + y = 100$ (nét liền); thử gốc tọa độ $O(0; 0)$ có $0 + 0 = 0 < 100$, nên miền nghiệm là nửa mặt phẳng bờ $d$ không chứa $O(0; 0)$ kể cả bờ $d$ (miền không bị gạch). (2) Biểu diễn miền nghiệm của $5x - 7y \le 0$: vì $d: 5x - 7y = 0$ đi qua $O(0; 0)$ nên lấy $M_0(0; 1) \notin d$, tính $5\cdot 0 - 7\cdot 1 = -7 < 0$, suy ra miền nghiệm là nửa mặt phẳng bờ $d$ chứa $M_0(0; 1)$ kể cả bờ $d$.

## [T1_B03_EXR01] block_type=exercise | printed_page=25 | pdf_page_index=25 | linked=T1_B03_THM01
Bài tập 2.2 và 2.3 (SGK tr. 25): (2.2) Biểu diễn miền nghiệm của mỗi bất phương trình sau trên mặt phẳng tọa độ $Oxy$: a) $3x + 2y \ge 300$; b) $7x + 20y < 0$. (2.3) Ông An thuê ô tô trong một tuần: từ thứ Hai đến thứ Sáu phí cố định $900$ nghìn đồng/ngày và $8$ nghìn đồng/km; thứ Bảy và Chủ nhật phí cố định $1\,500$ nghìn đồng/ngày và $10$ nghìn đồng/km. Gọi $x, y$ lần lượt là số kilômét đi trong ngày thường và hai ngày cuối tuần; viết bất phương trình để tổng số tiền phải trả không quá $14$ triệu đồng và biểu diễn miền nghiệm trên mặt phẳng tọa độ.
