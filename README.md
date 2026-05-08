# Railway Social Media Downloader

## Deploy
1. Upload this folder to a GitHub repository.
2. Create a Railway project from that repository.
3. Deploy.
4. Open the Railway public URL.

## Local test
```bash
pip install -r requirements.txt
python app.py
```
Open `http://localhost:5000`.

## Notes
- Downloads are stored in `/downloads` inside the app container.
- Railway storage is temporary unless you attach a Railway Volume and set `DOWNLOAD_DIR` to that volume path.
- YouTube/Instagram/TikTok/X may block Railway cloud IPs or require login/cookies. The app cannot guarantee downloads from every platform.
- Bulk downloads are limited by `MAX_BULK_URLS`, default `5`.
