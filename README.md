# Video Studio — tạo video short từ Threads

Ứng dụng desktop (Windows) dựng video dọc 9:16 kiểu "bài Threads + bình luận chạy trên nền":
dán link → app lấy bài gốc và các bình luận nhiều tim nhất → bạn sửa chữ, sắp xếp, nghe thử →
xuất MP4 1080×1920 có giọng đọc tiếng Việt, nền 3D / video nền, meme và nhạc nền.

Phần chụp Threads, làm sạch chữ, giọng đọc và ghép ffmpeg dựa trên
`D:\project\threads-shorts-automation` (bot Telegram), làm lại thành giao diện desktop.

## Chạy

Nhấp đúp **`run.bat`**. Lần đầu nó tự tạo môi trường Python 3.12, cài thư viện và Chromium
(vài phút). Cửa sổ app mở bằng Edge/Chrome ở chế độ ứng dụng (không có cửa sổ cmd; log ghi vào
`data/studio.log`); đóng cửa sổ là thoát. Bấm `run.bat` khi app đang chạy chỉ mở lại cửa sổ,
không chạy thêm bản thứ hai. Muốn xem log trực tiếp: `.venv\Scripts\python.exe -m studio`.

```powershell
.\run.bat
```

Chỉ chạy server (tự mở `http://127.0.0.1:8765` trong trình duyệt):

```powershell
.\run.bat --no-window
```

## Cách dùng (6 bước)

1. **Nguồn bài viết** — dán 1 link Threads (`threads.com/@user/post/...` hoặc `/share/...`),
   chọn số bình luận, bấm **1. Quét bài viết**. **Tự động A–Z** = quét xong dựng video luôn.
2. **Danh sách Box** — mỗi box là bài gốc hoặc 1 bình luận (xếp theo tim, nhiều nhất trước):
   tick/bỏ, ↑↓ đổi thứ tự, sửa chữ trực tiếp (thẻ trong video vẽ lại theo chữ đã sửa),
   **Nghe thử** từng box. Bấm vào box để xem trên khung 9:16 bên phải.
   - **Hiện từng dòng** (box có ảnh, vd. ảnh chụp tin nhắn): chú thích đọc trước, rồi ảnh mở
     dần từ trên xuống, mỗi bong bóng một nhịp kèm câu đọc. App tự tách dòng khi quét (theo
     khoảng trống giữa các bong bóng); bấm vào ảnh để thêm vạch cắt, kéo vạch để chỉnh, gõ chữ
     đọc cho từng dòng (trống = im lặng 1,2 s), **Tự tách dòng** để tách lại.
   - **Đọc chữ trong ảnh (VietOCR)**: khi quét, ảnh chụp tin nhắn / bình luận được đọc bằng
     [VietOCR](https://github.com/pbcquoc/vietocr) và điền sẵn chữ cho từng dòng.
     - *Ảnh chat*: mỗi bong bóng một dòng; vị trí ◀ trái / • giữa / ▶ phải = người nói.
     - *Ảnh chụp bình luận* (Facebook, TikTok, Threads…): mỗi bình luận một dòng, **tên người
       dùng tách riêng** sang cột "người nói" (không đọc), dòng "4 giờ · Thích · Phản hồi",
       "Xem 23 phản hồi…" không đọc nhưng vẫn hiện cùng bình luận của nó.
     - Tuỳ chọn *mỗi người nói một giọng*: người thứ hai trở đi lấy giọng khác trong Pool.
     - Nút **Tách + đọc chữ** (tách lại từ đầu) và **Đọc chữ (giữ vạch)** (giữ vạch đã chỉnh,
       chỉ đọc lại chữ). Model tải 1 lần vào `data/ocr/` (nhanh: vgg_seq2seq 90 MB; chính xác
       hơn: vgg_transformer 150 MB), chạy CPU: lần đầu ~20 s, sau đó ~1 s/ảnh.
     - OCR có thể sai dấu/cách chữ ở chữ nhỏ, xám, ảnh mờ — sửa lại trong ô trước khi render.
   - **Meme theo box/dòng**: ô 🎭 ở mỗi box và mỗi dòng — *Không*, *Ngẫu nhiên* hoặc một file cụ
     thể. Meme chỉ hiện ở đoạn đó (tối đa N giây, có tiếng nếu là video), không chạy suốt video.
     Khi quét, app tự gắn meme ngẫu nhiên cho ~N% box (đặt ở mục meme); nút *🎲 Meme ngẫu nhiên*
     / *Bỏ hết meme* trên danh sách box. Bố cục *Thẻ giữa*: meme là sticker đè góc dưới thẻ
     (GIF/PNG/WebP trong suốt đẹp nhất; có tuỳ chọn xoá nền xanh). Bố cục *Thẻ trên + khung
     meme*: meme hiện trong khung bo góc dưới thẻ.
3. **Giọng đọc** — *Random giọng*: mỗi box bốc ngẫu nhiên 1 giọng trong Pool đã tick;
   *Cố định*: 1 giọng cho bài gốc, 1 giọng cho bình luận. Thanh tốc độ 0.8x–1.5x.
   **Từ điển**: đổi cách đọc từ (vd. `AI` → `ây ai`); viết tắt phổ biến (ko, đc, mn…) có sẵn.
4. **Video nền, meme & bố cục**
   - Bố cục *Chỉ thẻ (nền full)* hoặc *Thẻ trên + Meme dưới* (meme ghép nối tiếp, tắt tiếng).
   - Nền: *Thư mục (Random)*, *1 file video*, hoặc *Hiệu ứng 3D* (14 hiệu ứng vẽ bằng ffmpeg,
     lặp mượt, tạo lần đầu vài giây rồi lưu lại).
   - Nhạc nền: tắt / 1 file / thư mục ngẫu nhiên; tự nhỏ đi khi có giọng đọc, nhỏ dần ở cuối.
   - Kiểu thẻ: *Vẽ lại* (sửa chữ được, màu Sáng/Tối) hoặc *Ảnh chụp gốc* của trang Threads.
5. **2. Tạo video (Render MP4)** — theo dõi tiến độ ở Console Log; xong thì xem ở tab
   *Video kết quả*, **Mở thư mục Output** để lấy file.
6. **Hàng loạt** — chọn *Nhiều link hàng loạt*, dán mỗi dòng 1 link, đặt *Mỗi link: N cmt* và
   *Số luồng xử lý đồng thời*, bấm **Bắt đầu tạo hàng loạt**. Bảng *Tiến độ hàng loạt* cho
   biết từng link: Chờ xử lý → Đang quét bài → Đang tạo TTS → Đang render → Thành công/Lỗi.
   Mỗi link ra 1 video; một link lỗi không chặn link khác. **Dừng tạo** để huỷ.

Thư mục mặc định (đổi được bằng nút **Duyệt**): `assets/backgrounds` (video nền),
`assets/memes` (mp4/gif), `assets/bgm` (mp3/m4a/wav…), `output` (video xuất ra).

## Thư viện chung trên Nextcloud

Nền, meme, nhạc dùng chung cho nhiều máy, lưu trên Nextcloud (mặc định
`https://nextcloud.iceteaofyoureyes.io.vn`, qua WebDAV).

1. Trên Nextcloud: ảnh đại diện → **Cài đặt cá nhân → Bảo mật** → *Thiết bị & phiên* →
   đặt tên (vd. "Video Studio") → **Tạo mật khẩu ứng dụng**. Nút *Tạo app password ↗* trong app
   mở đúng trang này.
2. Trong app, panel **4. Thư viện chung Nextcloud**: tick bật, nhập tên đăng nhập, dán app
   password → **Lưu** → **Kiểm tra kết nối**. App tạo sẵn các thư mục
   `VideoStudio/backgrounds`, `memes`, `bgm`, `output` trên Nextcloud.
3. **Đồng bộ ngay** (hoặc tự đồng bộ mỗi lần mở app):
   - file mới trên Nextcloud → tải về `data/cloud/<loại>/` trên máy (chỉ tải file chưa có);
   - file mới trong `assets/backgrounds`, `assets/memes`, `assets/bgm` → tải lên Nextcloud;
   - **không bao giờ xoá** file ở hai phía. Muốn bỏ một file khỏi thư viện chung: xoá trên
     Nextcloud, rồi xoá trong `data/cloud/` ở từng máy.
4. Khi dựng video, nền / meme / nhạc được chọn ngẫu nhiên từ **thư mục trên máy + bản tải từ
   Nextcloud**. Tick *Tự tải video đã xuất lên Nextcloud* để mỗi video xuất ra được đẩy lên
   `VideoStudio/output` (lỗi tải lên chỉ là cảnh báo, video trên máy vẫn còn).

App password được lưu trong `data/settings.json` trên máy này (không gửi lại giao diện, không
ghi vào log). Thu hồi bất cứ lúc nào ở trang Bảo mật của Nextcloud. Mỗi người trong nhóm nên
dùng app password của tài khoản mình, và thư mục `VideoStudio` có thể chia sẻ cho cả nhóm trên
Nextcloud (khi đó đặt *Thư mục chung* đúng đường dẫn thư mục được chia sẻ trong tài khoản họ).

## Đăng mạng xã hội

Mục **5. Đăng mạng xã hội** đăng video đã xuất lên TikTok, YouTube Shorts, Facebook Reels,
Instagram Reels và Threads.

| Nền tảng | Cách đăng | Cần gì |
|---|---|---|
| TikTok, Facebook Reels, Instagram Reels, Threads | Trình duyệt Edge tự mở trang đăng của nền tảng, chọn video, điền mô tả, bấm Đăng | Bấm **Kết nối** → **tự đăng nhập** trong cửa sổ vừa mở → đóng cửa sổ. Phiên lưu ở `data/social-profile`. |
| YouTube Shorts — *API chính thức* | YouTube Data API v3 (OAuth, PKCE) | Một OAuth client loại **Desktop app** trong dự án Google Cloud của bạn (bật *YouTube Data API v3*, thêm email của bạn vào *Test users*), tải file `client_secret_….json`, chọn nó ở mục 5 rồi bấm **Kết nối**. Token lưu ở `data/youtube_token.json`. |
| YouTube Shorts — *Trình duyệt* | YouTube Studio như các nền tảng trên | Đăng nhập Google trong cửa sổ Kết nối. |

- Render xong bấm **Đăng lên MXH** dưới khung xem trước (hoặc **Đăng** ở bảng hàng loạt, hoặc
  **＋ Đăng video có sẵn** ở tab *Đăng bài*). Tiêu đề và mô tả mặc định lấy từ chữ của bài gốc +
  hashtag ở mục 5; sửa được trước khi đăng.
- **Tự đăng mỗi video vừa render** (kể cả hàng loạt) lên các nền tảng đã tick.
- **Chạy thử**: điền hết nhưng không bấm Đăng, cửa sổ giữ 20 giây để bạn xem.
- Các lượt đăng chạy lần lượt; trạng thái, lỗi và link ở tab **Đăng bài** (lưu trong
  `data/social.json`).

Lưu ý:

- Google để video tải lên qua API ở chế độ **riêng tư** cho tới khi dự án Google Cloud qua
  [kiểm duyệt API](https://support.google.com/youtube/contact/yt_api_form); hạn mức miễn phí
  ~6 video/ngày; app Google ở chế độ *Testing* phải Kết nối lại sau 7 ngày.
- Đăng bằng trình duyệt phụ thuộc giao diện từng trang: khi nền tảng đổi giao diện, bước bị
  hỏng sẽ báo lỗi kèm tên bước. Tự động hoá đăng bài có thể trái điều khoản của nền tảng và
  có rủi ro bị hạn chế tài khoản; nên giữ nhịp đăng vừa phải.
- App không lưu hay nhập mật khẩu; đăng nhập luôn do bạn làm trong cửa sổ trình duyệt.

## Giọng đọc

| Loại | Giọng | Ghi chú |
|---|---|---|
| Edge (online, miễn phí) | Hoài My, Nam Minh + 9 biến thể (Nhỏ Ngọt Ngào, Giọng Bé, Nam Trầm, Robot VN…) | Biến thể = đổi cao độ/tốc độ của 2 giọng Edge. Cần mạng. |
| VieNeu (offline) | 25 giọng Bắc/Trung/Nam, nam & nữ | Chạy bằng CPU, chậm hơn (≈ thời lượng câu). Model ~650 MB tải lần đầu vào `%USERPROFILE%\.cache\huggingface`. |

Dịch vụ Edge **không chính thức** và hay chặn tạm khi gọi dồn dập (lỗi `NoAudioReceived`).
App gom mọi box cùng giọng vào 1 lần gọi, lưu cache từng câu, thử lại; nếu Edge vẫn lỗi và đã
cài VieNeu thì **tự đổi sang giọng offline cùng giới** và ghi cảnh báo trong log.

## Mở cho máy khác trong mạng (0.0.0.0)

Mặc định server chỉ nghe `127.0.0.1` (chỉ máy này). Để điện thoại / máy khác cùng mạng dùng
được: đặt `"server_host": "0.0.0.0"` trong `data/settings.json` (hoặc chạy
`run.bat --host 0.0.0.0`), rồi mở lại app.

- Máy khác phải mở **link có mã truy cập** (`http://<IP>:8765/?key=…`): bấm chip
  **Mở từ máy khác** ở góc trên để copy; link cũng ghi trong `data/studio.log`. Mã lưu ở
  `data/access_key.txt` (xoá file để đổi mã). Truy cập không có mã nhận lỗi 401.
- Ai có link là điều khiển được app, kể cả đăng bài lên tài khoản mạng xã hội đã kết nối:
  chỉ gửi cho người tin cậy. Kết nối là HTTP thường (không mã hoá) — tránh Wi-Fi công cộng.
- Tường lửa Windows chặn kết nối vào mặc định. Cho phép cổng 8765 trong mạng nội bộ
  (PowerShell chạy quyền Administrator):
  `New-NetFirewallRule -DisplayName "Video Studio 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 -RemoteAddress LocalSubnet -Action Allow`
- Hộp chọn file / thư mục ("Duyệt") và "Mở vị trí file" vẫn mở trên máy chạy app; đường dẫn
  là đường dẫn trên máy đó. Kết nối YouTube API chỉ làm được trên máy chạy app.

## Đăng nhập Chrome (tuỳ chọn)

Khi chưa đăng nhập, Threads chỉ hiện khoảng 15–20 bình luận đầu; "nhiều tim nhất" là trong số
đó. Bấm **Đăng nhập Chrome** → cửa sổ Chromium mở trang đăng nhập Threads → bạn **tự đăng
nhập** → đóng cửa sổ. Phiên được lưu trong `data/chrome-profile` và dùng khi tick
"Quét bằng Chrome Profile đã đăng nhập". App không lưu hay nhập mật khẩu của bạn.

## GPU NVENC

Tick **GPU NVENC** để mã hoá bằng card NVIDIA (nhanh hơn). Máy không có GPU NVIDIA thì ô này
bị khoá và video được mã hoá bằng CPU (libx264). App tự kiểm tra lúc khởi động.

## Giới hạn

- Chỉ Threads (bài công khai). Bài riêng tư / bị xoá / Threads đổi giao diện → quét có thể lỗi.
- Thẻ *Vẽ lại* không vẽ lại poll, video, bài trích dẫn phức tạp (ảnh của bài thì có);
  khi cần giữ nguyên giao diện, chọn *Ảnh chụp gốc*.
- Bản quyền: nhạc, meme, gameplay của người khác dễ bị TikTok/YouTube/Facebook tắt tiếng
  hoặc hạn chế. Nên dùng nội dung bạn có quyền sử dụng. Ảnh chụp có tên & ảnh đại diện người
  bình luận — cân nhắc trước khi đăng.
- Chưa có: nguồn meme online (Vlipsy…).

## Cấu trúc

```
studio/
  __main__.py   khởi động server + cửa sổ app
  server.py     API (FastAPI) + giao diện tĩnh + sự kiện realtime (SSE)
  service.py    quét / dựng / Tự động A–Z / hàng loạt nhiều luồng
  capture.py    đọc bài + bình luận Threads (Playwright), tải avatar & ảnh
  cards.py      vẽ thẻ bằng web/card.js trong Chromium (giống hệt bản xem trước)
  compose.py    dựng MP4: giọng, thẻ, nền, meme, nhạc (ffmpeg)
  voice.py      giọng Edge + VieNeu, cache, dự phòng offline
  cloud.py      thư viện chung Nextcloud (WebDAV): đồng bộ, tải video lên
  social.py     đăng mạng xã hội: trạng thái kết nối, hàng đợi, lịch sử
  poster.py     đăng qua trình duyệt (TikTok, Facebook, Instagram, Threads, YouTube Studio)
  youtube.py    YouTube Data API: OAuth + tải lên resumable
  backgrounds.py  14 hiệu ứng nền 3D (ffmpeg) + chọn file ngẫu nhiên
  media.py      chạy ffmpeg có tiến độ, xử lý WAV, kiểm tra NVENC
  settings.py   cài đặt lưu ở data/settings.json
  text/         làm sạch chữ, viết tắt → chữ đọc (từ dự án cũ)
web/            giao diện (index.html, app.js, styles.css, card.js/css)
tests/          test offline: .venv\Scripts\python -m pytest
```

## Đã kiểm chứng (2026-11-27, Windows 11, không GPU NVIDIA)

| Hạng mục | Kết quả |
|---|---|
| Quét link Threads thật (`/share/...`) | Bài gốc + đọc 16 bình luận khi cuộn, giữ top 8 theo tim, có avatar, ngày, ảnh trong bài |
| Dựng 1 link, bố cục *Chỉ thẻ*, nền *Cực Quang* | MP4 1080×1920, 30 fps, AAC, 18,7 s, render ~40 s |
| Bố cục *Thẻ trên + Meme dưới*, thẻ tối, nền Synthwave, nhạc nền | Đúng bố cục, meme bo góc, nhạc nhỏ dưới giọng |
| Hàng loạt 2 link, 2 luồng | 2/2 thành công; link không phải Threads bị bỏ qua |
| Giọng Edge + VieNeu offline, nghe thử | Chạy; Edge có lúc bị chặn tạm → dự phòng VieNeu |
| `pytest` | 28 test đạt (Nextcloud giả lập, tách dòng, gom bình luận, giọng theo người nói, caption, YouTube API giả lập) |
| Đăng MXH (2026-11-28) | Mở Edge trang đăng TikTok, phát hiện chưa đăng nhập và báo lỗi; YouTube API báo thiếu client_secret; chặn đường dẫn ngoài Output. **Chưa thử đăng thật** (cần tài khoản đã kết nối). |
| Hiện từng dòng + meme theo dòng | Ảnh chat 7 bong bóng: chú thích → mở dần từng dòng, meme ở dòng 3, 6 và 1 comment; cả 2 bố cục |
| Nextcloud thật | Đăng nhập app password, tạo thư mục, đồng bộ (chưa có file), tự tải video xuất lên chạy được |
| VietOCR | Ảnh chụp bình luận Facebook & TikTok thật trong bài đã quét: tách đúng từng bình luận + tên người dùng; ảnh chat: đúng từng bong bóng, trái/phải |

Chưa kiểm chứng: đồng bộ Nextcloud khi đã có file thật trên máy chủ, nút **Đăng nhập Chrome** với tài khoản thật, mã hoá NVENC (máy thử không có GPU
NVIDIA), hộp thoại **Duyệt** chọn thư mục (cần người bấm).
