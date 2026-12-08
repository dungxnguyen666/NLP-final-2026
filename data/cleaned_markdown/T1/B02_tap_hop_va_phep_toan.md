---
edition: "Toán 10 - Kết nối tri thức với cuộc sống (Tập 1)"
volume: 1
chapter: "I"
lesson_id: "B02"
lesson_order: 2
title: "Tập hợp và các phép toán trên tập hợp"
review_state: "confirmed"
---

## [T1_B02_DEF01] block_type=definition | printed_page=11 | pdf_page_index=10
Tập hợp được xác định bằng hai cách thường dùng: liệt kê các phần tử hoặc chỉ ra tính chất đặc trưng cho các phần tử. Tập hợp không chứa phần tử nào gọi là tập rỗng, kí hiệu $\varnothing$. Tập $A$ là tập con của tập $B$ ($A \subset B$) nếu mọi phần tử của $A$ đều thuộc $B$; $A = B$ khi và chỉ khi $A \subset B$ và $B \subset A$.

## [T1_B02_TBL01] block_type=table | printed_page=13 | pdf_page_index=12 | linked=T1_B02_DEF01
Các tập con thường dùng của $\mathbb{R}$: đoạn $[a; b] = \{x \in \mathbb{R} \mid a \le x \le b\}$; khoảng $(a; b) = \{x \in \mathbb{R} \mid a < x < b\}$; nửa khoảng $[a; b) = \{x \in \mathbb{R} \mid a \le x < b\}$ và $(a; b] = \{x \in \mathbb{R} \mid a < x \le b\}$; các khoảng vô cực $(-\infty; b)$, $(-\infty; b]$, $(a; +\infty)$, $[a; +\infty)$.

## [T1_B02_DEF02] block_type=definition | printed_page=15 | pdf_page_index=14 | linked=T1_B02_DEF01
Phép toán trên hai tập hợp $A, B$: Giao $A \cap B = \{x \mid x \in A \text{ và } x \in B\}$; Hợp $A \cup B = \{x \mid x \in A \text{ hoặc } x \in B\}$; Hiệu $A \setminus B = \{x \mid x \in A \text{ và } x \notin B\}$. Khi $A \subset E$, hiệu $E \setminus A$ gọi là phần bù của $A$ trong $E$, kí hiệu $C_E A$.

## [T1_B02_THM01] block_type=theorem | printed_page=16 | pdf_page_index=15 | linked=T1_B02_DEF02
Với hai tập hợp hữu hạn $A$ và $B$, số phần tử của hợp hai tập hợp được tính bởi công thức $n(A \cup B) = n(A) + n(B) - n(A \cap B)$. Nếu $A \cap B = \varnothing$ thì $n(A \cup B) = n(A) + n(B)$.

## [T1_B02_FIG01] block_type=figure | printed_page=17 | pdf_page_index=16 | assets=T1_B02_FIG01_number_line.png | linked=T1_B02_TBL01,T1_B02_DEF02
Hình minh họa trục số: Biểu diễn đoạn $A = [-1; 4]$ và khoảng $B = (2; 6)$ trên trục số thực, từ đó xác định trực quan tập giao $A \cap B = (2; 4]$, tập hợp $A \cup B = [-1; 6)$ và tập hiệu $A \setminus B = [-1; 2]$.

## [T1_B02_EX01] block_type=worked_example | printed_page=16 | pdf_page_index=15 | linked=T1_B02_DEF02
Ví dụ 1: Cho hai tập hữu hạn $A = \{1; 2; 3; 5\}$ và $B = \{2; 4; 5; 7\}$. Khi đó $A \cap B = \{2; 5\}$, $A \cup B = \{1; 2; 3; 4; 5; 7\}$, và $A \setminus B = \{1; 3\}$.

## [T1_B02_EX02] block_type=worked_example | printed_page=18 | pdf_page_index=17 | linked=T1_B02_THM01
Ví dụ 2: Lớp 10A có $40$ học sinh, trong đó $25$ em tham gia câu lạc bộ Toán, $18$ em tham gia câu lạc bộ Tin học và $8$ em tham gia cả hai câu lạc bộ. Theo công thức hợp hai tập hợp, số học sinh tham gia ít nhất một trong hai câu lạc bộ là $25 + 18 - 8 = 35$ học sinh.

## [T1_B02_ACT01] block_type=activity | printed_page=15 | pdf_page_index=14 | linked=T1_B02_TBL01,T1_B02_FIG01
Hoạt động thực hành trên trục số: Học sinh vẽ hai trục số song song để tìm phần bù $C_{\mathbb{R}}((-\infty; 3]) = (3; +\infty)$ và kiểm tra xem đầu mút $x = 3$ thuộc tập ban đầu hay thuộc phần bù.

## [T1_B02_EXR01] block_type=exercise | printed_page=19 | pdf_page_index=18 | linked=T1_B02_DEF02,T1_B02_FIG01,T1_B02_THM01
Bài tập luyện tập: Cho $A = (-2; 3]$ và $B = [1; 5)$. Tìm $A \cap B$, $A \cup B$, $A \setminus B$ và $C_{\mathbb{R}}(A \cup B)$, đồng thời biểu diễn kết quả trên trục số.
