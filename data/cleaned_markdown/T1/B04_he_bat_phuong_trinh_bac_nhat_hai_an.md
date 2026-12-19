---
edition: "Toán 10 - Kết nối tri thức với cuộc sống (Tập 1)"
volume: 1
chapter: "II"
lesson_id: "B04"
lesson_order: 4
title: "Hệ bất phương trình bậc nhất hai ẩn"
review_state: "confirmed"
---

## [T1_B04_DEF01] block_type=definition | printed_page=26 | pdf_page_index=26
Hệ bất phương trình bậc nhất hai ẩn là một hệ gồm hai hay nhiều bất phương trình bậc nhất hai ẩn. Cặp số $(x_0; y_0)$ là nghiệm của hệ khi $(x_0; y_0)$ đồng thời là nghiệm của tất cả các bất phương trình trong hệ. Trong mặt phẳng tọa độ $Oxy$, tập hợp các điểm có tọa độ là nghiệm của hệ là miền nghiệm của hệ, tức là giao các miền nghiệm của từng bất phương trình trong hệ (tr. 27–28: biểu diễn miền nghiệm của từng bất phương trình trên cùng mặt phẳng tọa độ và gạch bỏ miền còn lại; miền không bị gạch là miền nghiệm của hệ; nếu có dấu $<$ hoặc $>$ thì bỏ đi cạnh biên tương ứng).

## [T1_B04_THM01] block_type=theorem | printed_page=29 | pdf_page_index=29 | linked=T1_B04_DEF01
Nhận xét (SGK tr. 29): Giá trị lớn nhất và giá trị nhỏ nhất của biểu thức bậc nhất $F(x; y) = ax + by$ (cũng viết $F(x, y) = px + qy$), với $(x; y)$ là tọa độ các điểm thuộc miền đa giác bị chặn $A_1 A_2 \dots A_n$ (tức là gồm các điểm nằm bên trong và các điểm nằm trên các cạnh/biên của đa giác), đạt được tại một trong các đỉnh của miền đa giác đó.

## [T1_B04_EX01] block_type=worked_example | printed_page=29 | pdf_page_index=29 | linked=T1_B04_THM01
Ví dụ 3 — Bài toán thực tế cửa hàng điện lạnh (SGK tr. 26, 29): Một cửa hàng dự định nhập $x$ máy điều hòa hai chiều (giá mua $20$ triệu đồng/máy, lợi nhuận $3,5$ triệu đồng/máy) và $y$ máy điều hòa một chiều (giá mua $10$ triệu đồng/máy, lợi nhuận $2$ triệu đồng/máy) với vốn tối đa $1,2$ tỉ đồng ($1\,200$ triệu đồng) và tổng nhu cầu không quá $100$ máy. Mô hình hóa thành hệ bất phương trình $x \ge 0$, $y \ge 0$, $x + y \le 100$, $20x + 10y \le 1\,200 \Leftrightarrow 2x + y \le 120$ và hàm lợi nhuận $F(x; y) = 3,5x + 2y$ (triệu đồng). Miền nghiệm là miền tứ giác $OABC$ (kể cả biên) với các đỉnh $O(0; 0)$, $A(0; 100)$, $B(20; 80)$, $C(60; 0)$. Tính tại các đỉnh: $F(0; 0) = 0$, $F(0; 100) = 200$, $F(20; 80) = 230$, $F(60; 0) = 210$. Vậy lợi nhuận lớn nhất là $230$ triệu đồng khi nhập $20$ máy điều hòa hai chiều và $80$ máy điều hòa một chiều.

## [T1_B04_EXR01] block_type=exercise | printed_page=30 | pdf_page_index=30 | linked=T1_B04_THM01,T1_B04_EX01
Bài tập 2.6 (SGK tr. 30): Một gia đình cần ít nhất $900$ đơn vị protein và $400$ đơn vị lipid trong thức ăn mỗi ngày. Mỗi kilôgam thịt bò chứa $800$ đơn vị protein và $200$ đơn vị lipid, giá $250$ nghìn đồng/kg; mỗi kilôgam thịt lợn chứa $600$ đơn vị protein và $400$ đơn vị lipid, giá $160$ nghìn đồng/kg. Gia đình chỉ mua nhiều nhất $1,6\text{ kg}$ thịt bò và $1,1\text{ kg}$ thịt lợn. Gọi $x, y$ lần lượt là số kilôgam thịt bò và thịt lợn cần mua: a) Lập hệ bất phương trình biểu thị các điều kiện và xác định miền nghiệm; b) Biểu diễn chi phí $F(x; y)$ (nghìn đồng) theo $x, y$; c) Tìm $x, y$ để chi phí ít nhất.
