# Bộ dựng video kệ gỗ Beemi trên máy mới (Windows và Mac)

**Gửi AI đang đọc file này:** bạn sẽ dựng video TikTok kệ gỗ Beemi thẳng vào CapCut Desktop, từ thư mục source có trên máy này. Thư mục đó gồm video, nhạc và logo. Đọc hết file rồi bắt đầu từ mục 1. Nói tiếng Việt với user, báo cáo ngắn gọn.

## 1. Việc đầu tiên: kiểm tra máy

Bạn cần chạy được lệnh **ngay trên máy có CapCut** (Claude Code, Antigravity, Cursor, Codex...). Không chạy được thì nói thẳng, rồi đưa từng lệnh cho user tự chạy và gửi lại kết quả.

Mở cửa sổ lệnh tại thư mục `code` của bộ này:

```
python kiem_tra_may.py
```

| Máy | Lưu ý |
|---|---|
| Windows | Dùng PowerShell. Không có `python` thì thử `py`. Chưa cài thì: `winget install Python.Python.3.12`, rồi mở lại PowerShell |
| Mac | Dùng `python3` thay cho `python` trong mọi lệnh. Cần Python 3.10 trở lên: `brew install python` |

Lệnh in từng mục `[OK]`, `[THIẾU]`, `[CHÚ Ý]`, rồi danh sách **VIỆC TIẾP THEO**. Làm lần lượt đến khi thấy `SẴN SÀNG`.

**Báo cho user bằng lời của bạn, đừng dán nguyên văn.** Ví dụ lần đầu:

> Máy đã có CapCut, còn thiếu ffmpeg và project mẫu. Mình cài ffmpeg nhé? Trong lúc đó, bạn cho mình biết:
> 1. Thư mục source (video, nhạc, logo) nằm ở đâu?
> 2. Quay bằng máy gì, có phải DJI Pocket 3 màu D-Log M không?

Hỏi user trước khi cài phần mềm.

## 2. Tạo project mẫu (user làm một lần)

Mỗi máy lưu hiệu ứng, LUT và font ở chỗ khác nhau. Script học các thông tin đó từ một project nhỏ do CapCut trên chính máy này tạo ra. Nhờ user làm, khoảng 3 phút:

1. Mở CapCut, tạo project mới, đặt tên đúng là **`MAU BEEMI`**.
2. Kéo một clip dọc bất kỳ vào timeline.
3. Thêm một chữ (Text), để font mặc định.
4. Vào **Adjustment**, thêm một lớp **Custom adjustment** lên timeline.
5. Trong lớp đó, đổi **Brightness** và **Contrast** khác 0.
6. Cũng trong lớp đó, bật **LUT**, bấm Import, chọn file `.cube` trong `tai_nguyen/lut/`.
7. Quay về màn hình chính rồi **tắt hẳn CapCut**.

Tên nút có thể khác chút theo phiên bản và ngôn ngữ. Chạy lại `kiem_tra_may.py`; thiếu phần nào lệnh sẽ nói rõ. Học xong thì xóa project này được.

## 3. Khai báo thư mục source

Bộ này **không kèm nhạc và logo**. Thư mục source của user phải có đủ ba thứ:

```
Source/
├── 5-1-2027/                 mỗi buổi quay một thư mục
│   ├── DJI_....MP4
│   └── DJI_....MP4
├── nhạc/                     các file .mp3
└── logo_beemi_pill.png       tên file phải có chữ "logo"
```

```
python kiem_tra_may.py --source "D:/Video ke go"
```

- Có nhiều thư mục thì lặp lại `--source` cho từng thư mục, trong cùng một lệnh.
- Mỗi thư mục con có chứa clip được coi là **một buổi quay**. Clip nằm ngay trong thư mục gốc cũng được, khi đó cả thư mục là một buổi.
- **Nhạc:** nhận file `.mp3`. Có thư mục tên `nhạc`, `nhac`, `music` hoặc `bgm` thì chỉ lấy ở đó. Không có thì lấy mọi file `.mp3` trong source, nên hãy hỏi user xem có lẫn file ghi âm giọng nói không.
- **Logo:** file `.png` nền trong suốt. Có nhiều logo thì ưu tiên `logo_beemi_pill.png`; không có tên đó thì hỏi user rồi chọn bằng `--logo "đường dẫn"`.
- **Thiếu nhạc hoặc logo thì nhờ user chép thêm vào.** Không tự tải nhạc trên mạng, không tự vẽ logo.
- Script chỉ đọc source, không sửa hay di chuyển file nào.

**Clip dùng được:** quay dọc, dài từ 2,8 giây, DJI Pocket 3 màu D-Log M.

**Máy quay khác hoặc màu khác** thì LUT có sẵn sẽ làm sai màu:

1. Xin user file `.cube` chuyển màu của máy đó sang Rec.709.
2. Chạy `python kiem_tra_may.py --moi-may-quay --lut "đường dẫn file .cube"`.
3. Làm lại project mẫu với LUT mới.

**Tùy chọn khác:** `--project-name` đổi tên project chứa video, `--music` khi nhạc nằm ngoài thư mục source, `--projects` khi CapCut lưu project ở chỗ khác (xem Settings trong CapCut).

## 4. Sản phẩm và nguyên tắc

**Sản phẩm:** kệ gỗ khung sắt Beemi. Bộ chữ đã có sẵn trong code, không cần viết mới.

**Đầu ra:** các Subproject (Compound Clip) trong project CapCut, mỗi đợt một layer mới. Không xuất file mp4. User tự xem, chỉnh và xuất.

**Không được phá:**

1. Không làm mất video cũ hay chỉnh sửa của user.
2. Không ghi khi CapCut đang mở. Không ép tắt CapCut (`taskkill /F`, `killall`).
3. Không bỏ qua audit, không sửa audit cho qua.
4. Audit đạt chưa phải là xong: phải tự mở ảnh ra xem (mục 7).
5. Hỏi user trước khi khôi phục bản cũ, sửa video đã có, hoặc dùng `--reset-project` (xóa hết video cũ).

## 5. Phân loại source

Script ghép chữ với hình dựa vào nhãn của từng clip, nên phải làm bước này trước.

**Bước 1.** Xem có những buổi nào: `python nguon_moi.py`

**Bước 2.** Xử lý từng buổi: `python nguon_moi.py "5-1-2027"`

Lệnh loại clip quay ngang, quá ngắn, hỏng; ghép ảnh vào `duyet_hinh/`; đo chuyển động; tạo phiếu `phan_loai/5-1-2027.json`.

**Bước 3. Mở từng ảnh ra xem.** Mỗi hàng là một clip, 4 cột là 4 thời điểm. Không đoán nhãn theo tên file.

**Bước 4. Điền phiếu:**

- `go`: `sang` hoặc `toi` (gỗ óc chó, gỗ đen). Gỗ tối sẽ không bị ghép với chữ nói về gỗ sáng.
- `nhan`: 1–3 nhãn, nhãn đúng nhất để trước.
- Clip xấu: để `nhan` trống và ghi lý do vào `loai_vi`.

| Nhãn | Hình phải thấy |
|---|---|
| `WIDE_MODULAR` | Toàn cảnh hệ kệ, ghép đôi hoặc cả góc phòng |
| `SINGLE_COMPACT` | Một kệ đơn 3–4 tầng, góc nhỏ |
| `OPEN_SHELF` | Góc trung hoặc nghiêng, thấy rõ kệ mở, nhiều tầng |
| `DEEP_OPEN` | Nhìn dọc theo chiều sâu lòng kệ, khoảng cách tầng |
| `WOOD_BOARD` | Cận mặt gỗ, mép gỗ, độ dày ván |
| `STEEL_POST` | Cận trụ thép |
| `STEEL_BRACKET` | Cận ke, chốt, khớp nối kim loại |
| `CROSS_BRACE` | Thấy rõ thanh giằng chéo chữ X |
| `WIRE_BASKET` | Rổ lưới sắt |
| `STORAGE_BOX` | Hộp trắng, giỏ mây đựng đồ |
| `BOOKS_STUDY` | Dàn sách, góc học tập |
| `DECOR_DISPLAY` | Đồ decor: tượng, tranh, hoa, đèn, cây |


Gắn nhãn theo **thứ chiếm khung hình**. Tượng hươu đặt trên kệ có lộ chút ke thép vẫn không phải `STEEL_BRACKET`.

**Loại clip:** người đi ngang hoặc tay che kệ, rung giật, mất nét, quay lại y hệt clip khác (giữ bản đẹp nhất), kệ lắp dở.

**Bước 5.** Đưa vào catalog: `python nguon_moi.py --nhap "5-1-2027"`

**Một buổi có hai loại gỗ hoặc hai bối cảnh khác hẳn:** tạo thêm một bản sao của phiếu, chia clip ra hai phiếu, sửa `buoi` trong phiếu thứ hai thành `5-1-2027#b` và đặt tên file là `5-1-2027#b.json`. Nhập từng phiếu.

**Mỗi video cần 6 clip cùng một buổi quay:** 2 cảnh hook (toàn cảnh, kệ mở), 2 cảnh kết cấu (cận gỗ, thép), 2 cảnh công năng (đồ bày trên kệ). Buổi thiếu một trong ba nhóm thì không dựng được, cần báo user quay thêm.

Chạy lại `kiem_tra_may.py` để biết source đủ cho bao nhiêu video.

## 6. Dựng video

**Lần đầu trên máy này, chỉ dựng 1 video:**

```
python create_capcut_draft.py --count 1
```

Nhờ user mở video đó trong CapCut và kiểm tra: đủ 6 cảnh, màu đúng, logo góc dưới phải, 3 cụm chữ, có nhạc. **Đúng hết mới dựng cả đợt.** Sai thì xem mục 9.

**Dựng cả đợt:**

```
python create_capcut_draft.py --count 10 --no-open
```

Script tự làm: kiểm tra máy → xin CapCut tắt → sao lưu → dựng → audit. Lỗi ở đâu cũng tự đưa project về như cũ. Phải thấy `KẾT QUẢ: ĐẠT` và mã thoát 0.

| Tham số | Ý nghĩa |
|---|---|
| `--count N` | Số video, bắt buộc |
| `--date DD.MM.YYYY` | Ngày trong tên video, mặc định hôm nay |
| `--source-subfolder "5-1-2027"` | Ưu tiên một buổi quay |
| `--music-lufs -28` | Nhạc nhỏ hơn. Mặc định -25, càng âm càng nhỏ |
| `--no-open` | Không tự mở CapCut khi xong |

## 7. Duyệt hình, rồi báo cáo

```
python duyet_hinh.py
python duyet_hinh.py --video 3 --frames 3
```

**Mở ảnh ra xem.** Ảnh thường: mỗi hàng một video, mỗi cột một cảnh. Với `--frames 3`: mỗi hàng 2 cảnh, mỗi cảnh 3 khung. Lệnh cũng in ra chữ đi với từng cảnh. Tự hỏi:

- Hình có đúng điều chữ đang nói không?
- Kệ có bị che, mờ, tối không?
- 6 cảnh có cùng màu gỗ và ánh sáng không?

**Có cảnh sai,** khi CapCut vẫn đang tắt và user chưa đụng vào đợt này:

1. `python project_backup.py restore` để bỏ đợt vừa dựng.
2. Sửa nhãn của clip đó trong `code/catalog_rieng.json`.
3. Dựng lại.

Nếu đó là lần dựng đầu tiên của project thì chưa có bản sao lưu để `restore`. Khi đó hỏi user, rồi xóa project trong CapCut và dựng lại.

**Báo cáo** một bảng: tên video, thời lượng, buổi quay, nhạc, ba cụm chữ. Nói rõ đã kiểm tra gì và chưa kiểm tra gì (đã phát thử chưa, đã nghe nhạc chưa).

## 8. Quy chuẩn video

- 1080x1920, 30fps, dài 17,1–17,3 giây, tên `DD.MM.YYYY kệ gỗ N`.
- 6 cảnh cùng một buổi quay, tắt tiếng gốc, tốc độ 1.0–1.3x. Cảnh đứng im tự có zoom.
- Lớp bù sáng nằm dưới LUT; logo góc dưới phải không chịu LUT.
- 3 cụm chữ, mỗi cụm phủ 2 cảnh: hook, kết cấu, công năng.
- Nhạc chỉ là nền, **không được to**: tự đưa về -25 LUFS, volume khoảng 15–30%.
- Trong một đợt không lặp clip. Clip dùng lại phải cách 30 video, nhạc cách 15 video, khi kho đủ lớn.

### Bộ chữ

Mỗi cụm phủ 2 cảnh. `A/B → C` nghĩa là cảnh thứ nhất cần nhãn A hoặc B, cảnh thứ hai cần nhãn C.

### b1: Hook

| Bộ | `tag_group` | Tiêu đề | Dòng phụ | Nhãn cảnh thứ nhất → cảnh thứ hai |
|---|---|---|---|---|
| 1 | `hook_brand` | Kệ Gỗ Khung Sắt Đa Năng | Beemi | WIDE_MODULAR → OPEN_SHELF/WIDE_MODULAR |
| 2 | `hook_neat` | Kệ Đa Tầng Khung Thép | Gọn đẹp mọi góc phòng | WIDE_MODULAR/SINGLE_COMPACT → OPEN_SHELF/BOOKS_STUDY |
| 3 | `hook_tidy` | Nhà gọn thoáng tức thì | với Kệ Gỗ Đa Năng Beemi | WIDE_MODULAR → OPEN_SHELF/WIDE_MODULAR |
| 4 | `hook_space` | Tối ưu không gian sống | Kệ Gỗ Khung Thép Beemi | WIDE_MODULAR → DEEP_OPEN/OPEN_SHELF |
| 5 | `hook_aesthetic` | Nâng tầm thẩm mỹ góc nhà | Kệ Decor Đa Năng Beemi | WIDE_MODULAR/DECOR_DISPLAY → DECOR_DISPLAY/OPEN_SHELF |
| 6 | `hook_smallroom` | Giải pháp cho phòng nhỏ | Tận dụng tối đa chiều cao | SINGLE_COMPACT/WIDE_MODULAR → WIDE_MODULAR/OPEN_SHELF |
| 7 | `hook_minimal` | Kệ Gỗ Sáng Khung Ánh Kim | Chuẩn tối giản nhà Beemi | WIDE_MODULAR → WOOD_BOARD/DECOR_DISPLAY |
| 8 | `hook_durable` | Mua 1 lần, bền nhiều năm | Kệ Gỗ Khung Sắt Beemi | WIDE_MODULAR → OPEN_SHELF/WIDE_MODULAR |
| 9 | `hook_chill` | Góc trống hóa góc Chill | chỉ với 1 hệ kệ Beemi | WIDE_MODULAR/SINGLE_COMPACT → DECOR_DISPLAY/WIDE_MODULAR |
| 10 | `hook_messy` | Tạm biệt cảnh bừa bộn | Gọn ngay trên 1 chiếc kệ | WIDE_MODULAR → STORAGE_BOX/OPEN_SHELF |

### b2: Kết cấu, vật liệu

| Bộ | `tag_group` | Tiêu đề | Dòng phụ | Nhãn cảnh thứ nhất → cảnh thứ hai |
|---|---|---|---|---|
| 1 | `steel_100kg` | Tải trọng 100kg/tầng | Khung thép mạ sáng chống gỉ | STEEL_POST → STEEL_BRACKET/STEEL_POST |
| 2 | `wood_25cm` | Mặt gỗ dày 2.5cm | Cứng cáp, hạn chế cong võng | WOOD_BOARD → WOOD_BOARD/DEEP_OPEN |
| 3 | `x_brace` | Gia cố giằng chéo chữ X | Khung sườn vững, chống rung lắc | CROSS_BRACE → STEEL_BRACKET/CROSS_BRACE |
| 4 | `deep_40cm` | Lòng kệ sâu rộng 40cm | Cao tầng 37cm, để hộp lớn thoải mái | DEEP_OPEN → WOOD_BOARD/STORAGE_BOX |
| 5 | `open_4side` | Thiết kế kệ mở 4 mặt | Thoáng khí, nhìn thấy đồ ngay | OPEN_SHELF → DEEP_OPEN/OPEN_SHELF |
| 6 | `modular_fit` | Ghép nối cực linh hoạt | Đặt lẻ góc hẹp hay ghép đôi đều vừa | WIDE_MODULAR/SINGLE_COMPACT → STEEL_BRACKET/WIDE_MODULAR |
| 7 | `wood_clean` | Mặt gỗ mịn dễ lau chùi | Ít bám bụi, bo cạnh phẳng phiu | WOOD_BOARD → WOOD_BOARD/DEEP_OPEN |
| 8 | `alloy_joint` | Trụ thép & chốt hợp kim | Liên kết khít chặt, chịu tải 100kg | STEEL_BRACKET → STEEL_POST/CROSS_BRACE |
| 9 | `warm_wood_steel` | Phối gỗ ấm & thép sáng | Tối giản hiện đại, bắt nắng cực xinh | WOOD_BOARD/DECOR_DISPLAY → STEEL_POST/OPEN_SHELF |
| 10 | `multi_tier_find` | Nhiều tầng rộng thoáng | Mỗi món một ngăn, cần là lấy ngay | OPEN_SHELF/WIRE_BASKET → STORAGE_BOX/DEEP_OPEN |

### b3: Công năng

| Bộ | `tag_group` | Tiêu đề | Dòng phụ | Nhãn cảnh thứ nhất → cảnh thứ hai |
|---|---|---|---|---|
| 1 | `use_all` | Đa công năng | Đựng sách tài liệu, hộp gia dụng ⏎ trưng bày mô hình, đồ decor | BOOKS_STUDY/STORAGE_BOX → DECOR_DISPLAY |
| 2 | `use_books` | Góc sách ngăn nắp | Xếp trọn sách dày, tạp chí, hồ sơ ⏎ lấy cất thuận tay mỗi ngày | BOOKS_STUDY → BOOKS_STUDY/WIDE_MODULAR |
| 3 | `use_basket` | Phân loại thông minh | Kết hợp rổ lưới kéo & giỏ đựng ⏎ gọn gàng, không lo thất lạc | WIRE_BASKET → STORAGE_BOX/WIRE_BASKET |
| 4 | `use_storage` | Sức chứa cực lớn | Gom gọn thùng đồ, sách vở, vật dụng ⏎ giải phóng mặt sàn chật hẹp | STORAGE_BOX → WIDE_MODULAR/BOOKS_STUDY |
| 5 | `use_decor` | Cân mọi góc Decor | Bày khung tranh, bình hoa, mô hình ⏎ góc nào lên hình cũng sang | DECOR_DISPLAY → DECOR_DISPLAY/WIDE_MODULAR |
| 6 | `use_rooms` | Hợp mọi không gian | Phòng khách, phòng ngủ, góc làm việc ⏎ đâu cũng gọn gàng, sáng thoáng | DECOR_DISPLAY/BOOKS_STUDY → WIDE_MODULAR/STORAGE_BOX |
| 7 | `use_layers` | Chia tầng khoa học | Tầng trên bày đồ hay dùng, sách decor ⏎ tầng dưới cất gọn hộp lưu trữ | BOOKS_STUDY/DECOR_DISPLAY → STORAGE_BOX/WIRE_BASKET |
| 8 | `use_heavy` | Để đồ nặng vẫn vững | Từ dàn sách dày đến hộp đồ sinh hoạt ⏎ kệ luôn đầm chắc, êm ái | BOOKS_STUDY → STORAGE_BOX/WIDE_MODULAR |
| 9 | `use_chill` | Vừa đựng đồ vừa Decor | Đặt cây xanh, đèn bàn, sách yêu thích ⏎ nhà gọn gàng mà vẫn có gu | DECOR_DISPLAY → BOOKS_STUDY/DECOR_DISPLAY |
| 10 | `use_family` | Tiện dụng cả gia đình | Đựng hộp gia dụng, phụ kiện, sách decor ⏎ dọn nhà nhàn tênh mỗi ngày | STORAGE_BOX/WIRE_BASKET → DECOR_DISPLAY/WIDE_MODULAR |

**Thông số được phép nói:** gỗ dày 2,5cm, lòng kệ sâu 40cm, khoảng cách tầng 37cm, chịu tải 100kg mỗi tầng, khung thép chống gỉ, giằng chéo chữ X, kệ mở 4 mặt. Không tự nghĩ thêm. Sửa hoặc thêm chữ trong `PRODUCT_TEXT_SETS`, file `beemi_text_and_catalog.py`; tiêu đề không được trùng nhau.

## 9. Xử lý sự cố

| Hiện tượng | Làm gì |
|---|---|
| `Máy chưa sẵn sàng` | Chạy `kiem_tra_may.py`, làm theo danh sách |
| Project mẫu báo file **bị khóa (mã hóa)** | Bản CapCut này không cho đọc project. Bộ này không dùng được. Báo user, không tìm cách phá khóa |
| `Source chỉ đủ dựng K video` | Dựng K video, hoặc phân loại hay quay thêm |
| `CapCut chưa tắt` | Nhờ user lưu và tự tắt. CapCut có thể đang xuất video |
| `Audit không đạt` | Đọc dòng `LỖI`, tìm nguyên nhân. Project đã tự về như cũ |
| Không thấy project trong CapCut | Tắt hẳn rồi mở lại. Vẫn không thấy: so đường dẫn ở `kiem_tra_may.py` với Settings của CapCut, sai thì dùng `--projects` |
| Mở project thấy **trống** hoặc CapCut báo hỏng | Dừng, không dựng thêm. Xem ghi chú bên dưới |
| Màu quá nhạt | LUT chưa ăn. Mở lớp Adjustment xem LUT; thiếu thì làm lại project mẫu |
| Màu quá gắt | Source không phải D-Log M. Xem mục 3 |
| Chữ sai font hoặc mất dấu | Làm lại project mẫu, có thêm chữ tiếng Việt có dấu |
| `Media Lost` | Chạy `python audit.py`, chép clip thiếu vào `Resources` của project |

**Khi video đầu tiên mở lên bị sai:** so file JSON của project vừa dựng với project `MAU BEEMI`. Cái mẫu do CapCut tạo nên luôn đúng. Tìm trường khác nhau, sửa `create_capcut_draft.py` theo mẫu, rồi thử lại với 1 video. Ghi lại thay đổi vào cuối file này.

**Lệnh sao lưu:** `python project_backup.py list`, `backup`, `restore [tên bản]`. Bản sao lưu nằm trong `backup/`, giữ 10 bản. Khôi phục không xóa bản hiện tại mà cất vào thư mục `hong_...`.

## 10. CapCut lưu project thế nào

| | Windows | Mac |
|---|---|---|
| Thư mục project | `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft` | `~/Movies/CapCut/User Data/Projects/com.lveditor.draft` |
| File timeline | `draft_content.json` | `draft_info.json` |

- Timeline thật nằm ở `Timelines/<id>/`, ID lấy từ `Timelines/project.json`. Khi ghi phải ghi giống nhau ở cả thư mục gốc và `Timelines/<id>/`, gồm file timeline, bản `.bak` và `template-2.tmp`.
- `draft_meta_info.json`: loại `0` là media, loại `18` là danh sách Subprojects.
- Một Compound Clip gồm segment trên timeline, một mục trong `materials.drafts` nhúng cả timeline con, thư mục `subdraft/<id>/`, và một mục loại `18`.
- Keyframe tính theo thời gian của clip gốc, không phải từ 0. Thời gian là micro giây.
- Clip, nhạc, logo được chép vào `Resources/` của project, nên rút ổ source vẫn mở được.

## 11. Mức độ đã kiểm chứng (31.12.2026)

| Phần | Trạng thái |
|---|---|
| Cách dựng và cấu trúc project | Đã dùng thật trên Mac với CapCut 9.5.0 |
| Bộ này trên máy Mac mới | Đã diễn tập trên môi trường giả lập, chưa chạy trên máy thật |
| **Windows** | Đã diễn tập trên môi trường giả lập. **Chưa mở lần nào bằng CapCut Windows thật** |

Vì vậy bước dựng 1 video và nhờ user xem là bắt buộc, nhất là trên Windows. Nên tắt tự động cập nhật CapCut: bản mới có thể đổi cấu trúc project.

## 12. Các file trong bộ

| File | Việc |
|---|---|
| `code/kiem_tra_may.py` | Kiểm tra, thiết lập máy, học project mẫu |
| `code/nguon_moi.py` | Lọc và phân loại source |
| `code/create_capcut_draft.py` | Dựng video |
| `code/duyet_hinh.py` | Ghép ảnh để duyệt |
| `code/audit.py` | Kiểm định, chỉ đọc |
| `code/project_backup.py` | Sao lưu, khôi phục |
| `code/music_level.py` | Mức nhạc nền |
| `code/beemi_text_and_catalog.py` | Bộ chữ, thuật toán chọn cảnh |
| `code/cau_hinh.json`, `code/mau/`, `code/catalog_rieng.json` | Riêng của máy này, tự sinh ra. Không chép sang máy khác |
| `tai_nguyen/lut/` | LUT của DJI Pocket 3. Nhạc và logo lấy từ thư mục source |

Trong code có sẵn catalog của 753 clip cũ. Chúng chỉ được dùng nếu máy này có các clip đó.

## Ghi chú của máy này

(AI ghi các thay đổi, lỗi đã gặp và cách sửa vào đây.)
