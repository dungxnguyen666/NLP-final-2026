# Rà soát học liệu Chương VI giao TV1

Nguồn đối chiếu là [Toán 10 Kết nối tri thức với cuộc sống, Tập 2](../data/raw_pdfs/sgk_toan_10_tap2.pdf), Nhà xuất bản Giáo dục Việt Nam, bản PDF cục bộ 102 trang. SHA-256 của tệp là `fde62f33f3be53e430194b741b4fe477be4188dad04d466b2cd7c5c160ac4653`. Bảng dưới áp dụng cho bản này.

## Ranh giới bài và chỉ mục

| Mục | Trang in | `pdf_page_index` bắt đầu từ 0 |
| --- | ---: | ---: |
| B15 Hàm số | 4–10 | 4–10 |
| B16 Hàm số bậc hai | 11–18 | 11–18 |
| B17 Dấu của tam thức bậc hai | 19–24 | 19–24 |
| B18 Phương trình quy về phương trình bậc hai | 25–27 | 25–27 |
| C06_REV Bài tập cuối chương VI | 28–29 | 28–29 |

Trong bản PDF này, trang in 3 nằm ở index 3 và Chương VII bắt đầu ở trang in 30, index 30. Với những dòng cần dời nguồn nội dung, tra lại trang in trước khi đặt chỉ mục.

## Đối chiếu 21 chunk hiện có

Số trong cột cuối dùng cho cả `printed_page` và `pdf_page_index`. Với nội dung chạy qua nhiều trang mà chunk chỉ lưu một trang, tách theo trang hoặc ghi trang bắt đầu và chỉ tóm tắt phần xác định được từ trang đó.

| Chunk | Việc cập nhật và vị trí SGK | Trang/index |
| --- | --- | ---: |
| `T2_B15_DEF01` | Giữ ý định nghĩa đồ thị. Mục 2, cạnh HĐ4 và Hình 6.2. | 7 |
| `T2_B15_DEF02` | Giữ ý biến số, hàm số, tập xác định và tập giá trị ở khung cuối phần khái niệm. | 6 |
| `T2_B15_THM01` | Giữ nội dung đồng biến và nghịch biến. Khung ở mục 3 là định nghĩa, phần đọc đồ thị nằm ở chú ý cuối trang. | 8 |
| `T2_B15_EX01` | Thay ví dụ tổng hợp bằng mô tả Ví dụ 3. SGK tách bài tìm tập xác định của căn và phân thức thành hai câu riêng. | 6 |
| `T2_B15_EXR01` | Đổi sang mô tả Bài 6.5 về vẽ và xét chiều biến thiên của đồ thị. Đề cũ dùng đoạn `[-2; 4]` và hai hoành độ tự đặt. | 9 |
| `T2_B16_DEF01` | Giữ ý định nghĩa hàm bậc hai và tập xác định. Có thể liên kết với HĐ1 về diện tích rào vườn. | 11 |
| `T2_B16_THM01` | Dời về khung tổng kết đỉnh, trục đối xứng, chiều mở và các bước vẽ. | 14 |
| `T2_B16_EX01` | Thay mẫu tìm hệ số bằng mô tả Ví dụ 1, lập bảng giá trị cho mô hình diện tích rào vườn. | 12 |
| `T2_B16_EX02` | Thay mẫu tự tạo bằng mô tả Ví dụ 2, vẽ parabol mở xuống, xác định đỉnh, chiều biến thiên và giá trị lớn nhất. Đồ thị SGK là Hình 6.12. | 15 |
| `T2_B16_FIG01` | Thay tài sản minh họa nếu gắn với Hình 6.12. Hình hiện tại vẽ parabol của mẫu tự tạo và khác hình SGK. Nếu dùng đồ thị dựng lại, ghi rõ trong mô tả ảnh. | 15 |
| `T2_B16_ACT01` | Dùng HĐ2 về đồ thị mô hình diện tích rào vườn. HĐ2 bắt đầu trang 12, Hình 6.10 và phần tìm điểm cao nhất ở trang 13. | 12–13 |
| `T2_B16_EXR01` | Thay bài tự tạo bằng mô tả Bài 6.7–6.8 về vẽ parabol và xác định các khoảng đơn điệu. | 16 |
| `T2_B17_DEF01` | Giữ ý định nghĩa tam thức bậc hai và điều kiện hệ số bậc hai khác 0. | 19 |
| `T2_B17_THM01` | Dời về khung định lí dấu. Ghi đủ trường hợp bằng 0 tại nghiệm, bao gồm nghiệm kép và hai nghiệm phân biệt. | 21 |
| `T2_B17_EX01` | Dùng Ví dụ 1 ở trang 21, minh họa ba trường hợp của biệt thức. Nếu cần một tình huống vận dụng bất phương trình, dùng Ví dụ 3 về rào vườn trang 23. | 21 |
| `T2_B17_EXR01` | Thay biểu thức hiện có bằng mô tả Bài 6.16. Bài 6.17 là bài tham số, Bài 6.18–6.19 là bài vận dụng. | 24 |
| `T2_B18_THM01` | Hai quy trình nằm ở hai khung khác nhau. Dạng căn bằng căn ở trang 25. Dạng căn bằng biểu thức bậc nhất ở trang 26. Cả hai đều thử nghiệm vào phương trình gốc. | 25–26 |
| `T2_B18_EX01` | Nếu giữ dạng căn bằng biểu thức bậc nhất, dùng mô tả Ví dụ 2 trang 26, có nghiệm ngoại lai bị loại và nghiệm đúng sau khi thử lại. Ví dụ 1 của dạng căn bằng căn ở trang 25. | 26 |
| `T2_B18_EXR01` | Thay hai đề hiện tại bằng mô tả Bài 6.20–6.21 ở phần bài tập. | 27 |
| `T2_C06_REV01` | Gắn tổng hợp với nhóm câu 6.24–6.34 và ghi rõ đây là tổng hợp từ bài tập. Trang 28 bắt đầu phần trắc nghiệm và tự luận. | 28–29 |
| `T2_C06_EXR01` | Thay bài cổng vòm tự tạo bằng Bài 6.34, bài toán dự báo số máy tính xách tay bán ra bằng hàm bậc hai. Bài 6.32 và 6.33 có thể dùng nếu cần bài về bất phương trình và phương trình chứa căn. | 29 |

Lưu ý với dữ liệu B16: parabol `y = x² − 4x + 3` có trong HĐ2 của **B17**, trang 19. Mẫu B16 đang dùng cùng biểu thức này có thể tiếp tục phục vụ test offline. Khi đổi kho thật sang nguồn SGK, cập nhật các ca retrieval/Q&A đang giả định mẫu đó là Ví dụ 2 của B16 và giữ chặn truy xuất B17 khi soạn B16.

## Mục tiêu đề cương cần đồng bộ

| Bài | Đề xuất sửa mục tiêu trong `data/syllabus_index.json` |
| --- | --- |
| B15 | Giữ khái niệm hàm số và đọc đồ thị. Bổ sung nhận biết mô hình cho bằng bảng, biểu đồ hoặc công thức và vận dụng vào tình huống thực tiễn, theo khung kỹ năng trang 4. |
| B16 | Giữ nhận biết hàm bậc hai, đỉnh, trục và chiều mở. Bổ sung lập bảng giá trị, giải thích tính chất từ đồ thị và áp dụng vào bài toán thực tế. Đối chiếu khung trang 11 và bảng trang 15. |
| B17 | Giữ giải thích định lí dấu dựa trên đồ thị và giải bất phương trình bậc hai. Nêu ứng dụng thực tiễn trong mục tiêu chính theo trang 19. Để tham số ở mức luyện tập mở rộng theo Bài 6.17. |
| B18 | Giữ hai dạng phương trình chứa căn đã nêu, bước bình phương và thử nghiệm gốc. Nêu rõ căn phải có nghĩa và vế phải của dạng căn bằng biểu thức bậc nhất phải không âm tại nghiệm. |
| C06_REV | Dùng tên mục lục “Bài tập cuối chương VI”. Bổ sung tập xác định, tập giá trị, bài toán vận dụng hàm bậc hai và ôn hai dạng phương trình chứa căn. |

Giữ ID bài, ID mục tiêu và các liên kết ổn định khi cập nhật cùng một nội dung. Các mục tiêu đã đối chiếu có thể đi qua bước `reviewed`. Chuyển sang `confirmed` sau khi nhóm hoặc giáo viên xác nhận yêu cầu cần đạt. TV1 cập nhật 5 Markdown và syllabus, rồi tái sinh `chunks.jsonl`, manifest và FAISS trong cùng lần thay đổi để hash nhất quán.

## Ghi chú tích hợp cho TV4 và TV5

- TV4 gửi `ActivityPatch` với đúng trường trong schema. Từ commit `2edbdea`, trường ngoài schema sẽ bị trả lỗi.
- TV5 dùng mock patch đúng đường dẫn mà Critic báo. Với lỗi `practice.tiers[0].hints`, cập nhật gợi ý của tầng hỗ trợ và giữ các tầng còn lại.
