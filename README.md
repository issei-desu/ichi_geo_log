# Ichi Geo Log - ラズパイ位置情報サーバー & Web日次公開 / LINE管理Bot

スマホ（OwnTracks / iOSショートカット等）から送信される位置情報をラズパイ（SQLite）に記録し、**GitHub Pages（毎日24時自動更新・暗号化地図ダッシュボード）** や **公式LINEアカウント** で確認できるサーバーです。

---

## 0. GitHub Pages による Web 公開（毎日24時自動アップロード・暗号化対応）

公開リポジトリでも第三者に位置情報を見られないよう、`geo_log.db` の内容を **AES-256-GCM（PBKDF2-HMAC-SHA256）** で暗号化して `docs/data.enc.json` に出力し、ブラウザ上で秘密のトークン付きURL（`#k=<トークン>`）を使って復号表示します。

### 閲覧URL（秘密のトークン付き）
```text
https://issei-desu.github.io/ichi_geo_log/#k=<.envのWEB_VIEW_TOKENの値>
```
- `#k=...` はブラウザ内のみで復号に使用され、サーバーログ等には送信されません。
- トークンなしで開いた場合はロック画面（トークン入力フォーム）が表示されます。
- `.env` や `geo_log.db` は `.gitignore` で除外されており、GitHub にはアップロードされません。

### GitHub Pages の初期設定（初回のみ）
1. GitHub のリポジトリ `issei-desu/ichi_geo_log` の **Settings → Pages** を開く
2. **Source** を `Deploy from a branch` にし、**Branch** に `main`、フォルダに **`/docs`** を選択して **Save**

### 手動アップロード / テスト実行
```bash
# 暗号化JSON生成のみ（git push しないテスト）
python3 /home/ichi4b/ichi_geo_log/publish_github.py --no-push

# 暗号化JSON生成 ＋ GitHub (origin/main) へ自動コミット＆push
python3 /home/ichi4b/ichi_geo_log/publish_github.py
```

### 毎日 24:00（0:00 JST）の自動実行設定
- **cron を使う場合（設定済み）**:
  ```cron
  0 0 * * * /usr/bin/python3 /home/ichi4b/ichi_geo_log/publish_github.py >> /home/ichi4b/ichi_geo_log/publish_github.log 2>&1
  ```
- **systemd timer を使う場合**:
  ```bash
  sudo cp /home/ichi4b/ichi_geo_log/ichi-geo-log-publish.service /etc/systemd/system/
  sudo cp /home/ichi4b/ichi_geo_log/ichi-geo-log-publish.timer /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now ichi-geo-log-publish.timer
  ```

---

## 1. ラズパイを外部公開するおすすめの方法

現在このラズパイ（`ras4`）では **`cloudflared`（Cloudflare Tunnel）** と **`tailscaled`（Tailscale）** の両方が稼働しています。LINEのWebhookには **HTTPS URLが必須** であるため、以下のいずれかが最も安全かつ手軽です（ルーターのポート開放は不要です）。

### おすすめ①：Tailscale Funnel（独自ドメイン不要・URL固定で一番手軽）
すでにTailscaleをお使いの場合、以下の1コマンドだけで永続的なHTTPS URL（`https://<マシン名>.<tailnet名>.ts.net`）を公開できます。
```bash
sudo tailscale funnel --bg 5050
```
- 発行された `https://ras4.<tailnet名>.ts.net` がそのまま外部公開URLになります。

### おすすめ②：Cloudflare Tunnel（独自ドメインをお持ちの場合・または一時テスト）
- **独自ドメインがある場合**: Cloudflare Zero Trustダッシュボード（または `~/.cloudflared/config.yml`）のPublic Hostname設定に `http://localhost:5050` を追加します。
- **今すぐ無料で動作テストしたい場合（Quick Tunnel）**:
  ```bash
  cloudflared tunnel --url http://localhost:5050
  ```
  表示される `https://xxxx.trycloudflare.com` をテスト用URLとして使えます。

---

## 2. サーバーのセットアップ手順

### Step 1: `.env` ファイルの作成
```bash
cd /home/ichi4b/ichi_geo_log
cp .env.example .env
nano .env
```
`.env` 内の以下の項目を設定します：
- `LOCATION_API_TOKEN`: スマホからの位置情報送信時に使う秘密のトークン（任意の英数字文字列）
- `LINE_CHANNEL_SECRET`: LINE Developersコンソールの「Messaging API設定 / チャネル基本設定」にあるチャネルシークレット
- `LINE_CHANNEL_ACCESS_TOKEN`: LINE Developersコンソールの「Messaging API設定」で発行したチャネルアクセストークン（長期）
- `ALLOWED_LINE_USER_IDS`: 最初は空欄のままでOKです（起動後にLINEで「ID」と送ると自分のUser IDが分かります）

### Step 2: サーバーの起動
```bash
python3 /home/ichi4b/ichi_geo_log/app.py
```
常駐化（ラズパイ再起動時にも自動起動）させる場合は、同梱の `ichi-geo-log.service` を登録します：
```bash
sudo cp /home/ichi4b/ichi_geo_log/ichi-geo-log.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ichi-geo-log.service
sudo systemctl status ichi-geo-log.service
```

---

## 3. 公式LINEアカウント（LINE Developers）の設定

1. [LINE Developers コンソール](https://developers.line.biz/console/) で **Messaging API** チャネルを作成します。
2. **Messaging API設定** タブを開き、**Webhook URL** に以下を設定して「検証」を押し、**「Webhookの利用」をオン** にします：
   ```text
   https://<あなたの公開URL>/webhook/line
   ```
3. LINE Official Account Manager（またはMessaging API設定画面）で **「応答メッセージ（自動応答）」をオフ**、**「Webhook」をオン** にします。
4. 友だち追加してトーク画面で `ID` と送信すると、あなたの `User ID`（`U`から始まる文字列）が返信されます。それを `.env` の `ALLOWED_LINE_USER_IDS` に設定すると、あなた以外の第三者からは位置情報を見られなくなります。

---

## 4. スマホ側のバックグラウンド自動送信設定

### 方法A：OwnTracks アプリを使う場合（iOS / Android 対応・おすすめ）
1. スマホに **OwnTracks**（無料）をインストールします。
2. 設定（Preferences / Connection）を開き、以下を設定します：
   - **Mode**: `HTTP`
   - **URL**: `https://<あなたの公開URL>/api/location`
   - **Authentication**: オン
     - **Username / UserID**: 任意の名前（例: `ichi4b`）
     - **Password**: `.env` に設定した `LOCATION_API_TOKEN` の値
   - **Device ID / Tracker ID**: 任意の端末識別名（例: `iphone`）

### 方法B：iOS「ショートカット」や汎用HTTPアプリから送る場合
- **URL**: `https://<あなたの公開URL>/api/location`
- **メソッド**: `POST`
- **ヘッダー**: `Authorization: Bearer <LOCATION_API_TOKEN>` （またはURL末尾に `?token=<LOCATION_API_TOKEN>`）
- **JSONボディ**:
  ```json
  {
    "lat": 35.681236,
    "lon": 139.767125,
    "device": "iphone",
    "battery": 85
  }
  ```

---

## 5. LINEで使えるコマンド一覧

| LINEで送るメッセージ | 動作 |
| :--- | :--- |
| `現在地` または `どこ` | 最新の位置情報（LINEマップピン＋日時・バッテリー・GoogleマップURL）を返信 |
| `履歴` または `履歴 10` | 直近5件（数字指定で最大20件）の移動履歴とGoogleマップURL一覧を返信 |
| `ステータス` | 記録件数と登録デバイスごとの最終受信日時を返信 |
| `ID` | 自分のLINE User IDを表示（アクセス制限設定用） |
| `ヘルプ` | コマンド一覧を表示 |
| （LINEの位置情報送信） | トーク画面の「＋」＞「位置情報」から手動で現在地を記録することも可能 |
