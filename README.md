# 🙏 Vrindavan Yatra — Guest & Aadhaar Manager (8th March 2027)

Smart web app mapped to your Google Sheet for managing wedding travel guests, automatically matching uploaded Aadhaar cards via AI Vision OCR, updating the Google Sheet, generating Received/Pending reports, and enabling 1-click Aadhaar card downloads.

## ✨ Key Features
- **Google Sheet Sync**: Automatically reads your live guest list (`1xQjSp8HO5EAPAXoDmxSoNkiWaZ8Tr791rcDrCh10oMo`), including paired family & individual member rows.
- **Smart Aadhaar Upload & Auto-Match**: Drag & drop single or multiple Aadhaar images/PDFs. Gemini Vision extracts the guest name, guardian name, DOB, and last 4 digits, fuzzy-matches to the exact guest & family, stores the file, and updates Column H (`Aadhar Recived`) & Column J (`Remarks`) in Google Sheets.
- **Two Separate Report Buttons**:
  - **Aadhaar Received Report**: View & export CSV of all received guests, with 1-click Aadhaar download.
  - **Aadhaar Pending Report**: View & export CSV of pending guests, with **1-click WhatsApp Reminder** buttons.
- **Quick Passenger Search**: Instant autocomplete search by guest name, family name, or mobile number with **1-click Aadhaar download**.
- **Bulk ZIP Export**: Download all received Aadhaar cards organized in family folders in one ZIP file.

## 🚀 Deploy on Render
1. Push the `vrindavan-yatra-app` folder to a GitHub repository.
2. In [Render Dashboard](https://dashboard.render.com/), click **New +** → **Web Service** (or **Blueprint** using `render.yaml`).
3. Set:
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. Add Environment Variables in Render:
   - `GOOGLE_SHEET_ID`: `1xQjSp8HO5EAPAXoDmxSoNkiWaZ8Tr791rcDrCh10oMo`
   - `GEMINI_API_KEY`: Your Google AI Studio API key (for automatic Aadhaar card OCR).
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: Single-line JSON of a Google Cloud Service Account key (required for 2-way write-back to Google Sheets).
     - *How to enable 2-way Google Sheet write*: Create a Service Account in Google Cloud Console, enable **Google Sheets API**, download the JSON key, and **Share** your Google Sheet as **Editor** with the service account's `client_email`.

## 💻 Run Locally
```bash
cd vrindavan-yatra-app
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
Open http://localhost:8000 in your browser.
