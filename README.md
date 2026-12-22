<div align="center">

# SmartInvoice AI

### AI-Powered Invoice OCR & Intelligent Data Extraction

A Django-based invoice management application that combines image preprocessing, Tesseract OCR, and Google Gemini Vision to extract invoice information for human review.

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.x-092E20?logo=django&logoColor=white)](https://www.djangoproject.com/)
[![MySQL](https://img.shields.io/badge/Database-MySQL-4479A1?logo=mysql&logoColor=white)](https://www.mysql.com/)
[![OCR](https://img.shields.io/badge/OCR-Tesseract-333333)](https://github.com/tesseract-ocr/tesseract)
[![AI](https://img.shields.io/badge/AI-Google%20Gemini-8E75B2)](https://ai.google.dev/)

</div>

---

## Overview

SmartInvoice AI helps users digitize invoice images and extract structured information. Users can upload an invoice image, run OCR and AI-assisted extraction, review and correct the extracted values, and export invoice records.

The application is designed with a human-review workflow: OCR and AI extraction can make mistakes, so extracted information should be checked before it is used for accounting or business decisions.

## Features

- **User authentication** using Django's built-in authentication.
- **Invoice image upload** for supported image formats.
- **Image preprocessing** with OpenCV to assist OCR.
- **Text recognition** using Tesseract OCR.
- **AI-assisted extraction** using Google Gemini Vision, with rule-based extraction support.
- **Invoice field extraction**, including supplier and buyer details, GSTIN, invoice number, dates, currency, tax and amount fields.
- **Line-item extraction** for invoice descriptions, HSN/SAC, quantity, unit, rate, tax percentage and amount.
- **Invoice review and editing** so users can correct extracted information.
- **Invoice dashboard and listing** to view stored invoices and their statuses.
- **CSV export** of invoice records.
- **Invoice validation support** for reviewing extracted data.

## Technology Stack

| Area             | Technology                                             |
| ---------------- | ------------------------------------------------------ |
| Backend          | Python, Django                                         |
| Database         | MySQL                                                  |
| OCR              | Tesseract OCR, pytesseract                             |
| Image processing | OpenCV, NumPy, Pillow                                  |
| AI extraction    | Google Gemini API (`google-genai`)                     |
| Data export      | Python CSV utilities, openpyxl, ReportLab dependencies |
| Frontend         | Django templates, HTML, CSS                            |
| Configuration    | python-dotenv                                          |

## Application Workflow

1. Sign in to the application.
2. Upload an invoice image.
3. The application preprocesses the image and performs OCR.
4. Gemini-assisted and/or rule-based extraction identifies invoice fields and line items.
5. Review the extracted values and correct any uncertain or incorrect fields.
6. Save the reviewed invoice.
7. View invoice records and export the invoice list as CSV.

## Project Structure

```text
SmartInvoice_AI/
├── backend/
│   ├── config/
│   │   ├── settings.py
│   │   ├── urls.py
│   │   └── wsgi.py
│   ├── invoices/
│   │   ├── migrations/
│   │   ├── services/
│   │   │   ├── extractor.py
│   │   │   ├── invoice_validator.py
│   │   │   └── ocr_engine.py
│   │   ├── admin.py
│   │   ├── forms.py
│   │   ├── models.py
│   │   ├── urls.py
│   │   └── views.py
│   ├── static/
│   │   └── css/
│   ├── templates/
│   ├── .env.example
│   ├── .gitignore
│   ├── manage.py
│   └── requirements.txt
└── README.md
```

## Requirements

- Python 3.11 or later
- MySQL 8 or later
- Tesseract OCR installed on your machine
- Google Gemini API key (for Gemini-assisted extraction)
- Git

## Installation and Setup

### 1. Clone the repository

```bash
git clone https://github.com/mayur8-00/SmartInvoice-AI.git
cd SmartInvoice-AI
```

> The current GitHub repository was initialized from the Django `backend` directory. If your repository contains `manage.py` at its root, continue with the commands below from the repository root. If you later reorganize it into a `backend/` directory, first run `cd backend`.

### 2. Create and activate a virtual environment

**Windows PowerShell:**

```powershell
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
```

If PowerShell blocks activation for the current terminal session:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\venv\Scripts\Activate.ps1
```

### 3. Install Python dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Install Tesseract OCR

Install Tesseract OCR for your operating system.

On Windows, the executable is commonly located at:

```text
C:\Program Files\Tesseract-OCR\tesseract.exe
```

Verify the installation:

```powershell
tesseract --version
```

If the command is not recognized, add the Tesseract installation directory to your Windows `PATH`, or configure its full path in the `.env` file.

### 5. Create the MySQL database

Log in to MySQL and run:

```sql
CREATE DATABASE smartinvoice_db
CHARACTER SET utf8mb4
COLLATE utf8mb4_unicode_ci;
```

Create a dedicated database user and grant access (replace the example password with a strong, unique password):

```sql
CREATE USER 'smartinvoice_user'@'localhost'
IDENTIFIED BY 'replace-with-a-strong-password';

GRANT ALL PRIVILEGES ON smartinvoice_db.*
TO 'smartinvoice_user'@'localhost';

FLUSH PRIVILEGES;
```

### 6. Configure environment variables

Create a local `.env` file by copying the example:

```powershell
Copy-Item .env.example .env
```

Update `.env` with your own local settings:

```env
DJANGO_SECRET_KEY=replace-with-a-long-random-secret
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost

DB_NAME=smartinvoice_db
DB_USER=smartinvoice_user
DB_PASSWORD=replace-with-your-database-password
DB_HOST=127.0.0.1
DB_PORT=3306

TESSERACT_CMD=C:/Program Files/Tesseract-OCR/tesseract.exe

GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=your-supported-gemini-model
```

Never commit `.env`, real API keys, database passwords, Django secret keys, or uploaded invoice files to GitHub. Keep `.env` local.

### 7. Apply migrations

```bash
python manage.py migrate
```

### 8. Create an administrator account

```bash
python manage.py createsuperuser
```

### 9. Run the development server

```bash
python manage.py runserver
```

Open the application at:

```text
http://127.0.0.1:8000/
```

## Configuration Notes

- `DJANGO_SECRET_KEY` should be a private, randomly generated value.
- Keep `DJANGO_DEBUG=True` only for local development. Set it to `False` in production.
- Set `DJANGO_ALLOWED_HOSTS` to the exact hostnames used by your deployment.
- `GEMINI_API_KEY` is required for Gemini-assisted extraction. Without a valid key, the application may use its rule-based extraction path where supported.
- Configure `TESSERACT_CMD` to match the Tesseract executable path on your machine.

## Screenshots

Screenshots can be added here to demonstrate the application interface.

Suggested screenshots:

- Dashboard
- Invoice upload page
- Invoice detail and review page
- Extracted invoice fields and line items
- Invoice list and CSV export

Add screenshots to a repository folder such as `docs/screenshots/`, then embed them like this:

```markdown
![Dashboard](docs/screenshots/dashboard.png)
![Invoice review](docs/screenshots/invoice-review.png)
```

## Important Notes and Limitations

- OCR and AI extraction are probabilistic and may return incomplete or incorrect values.
- Always verify supplier details, invoice numbers, dates, GSTINs, tax amounts, totals and line items before relying on extracted data.
- This project currently focuses on invoice image processing. Do not assume PDF ingestion or production-grade multi-tenant access controls unless those features are separately implemented and tested.
- The project is a development application and should be security-hardened before handling real customer or financial records.

## Production Readiness Checklist

Before deploying for real users:

- Set `DEBUG=False` and use a strong secret key.
- Configure HTTPS, secure cookies, CSRF trusted origins and exact allowed hosts.
- Store invoice uploads in private storage with strict access controls.
- Add upload size limits, file-type/signature validation and malware scanning.
- Add authorization and tenant isolation if multiple organizations will use the system.
- Add audit logging, backups, retention policies, monitoring and error reporting.
- Validate GSTINs, tax calculations and invoice rules with appropriate domain expertise.
- Add automated tests and background processing/retry handling for large OCR workloads.

## Author

**Mayur Devkar**

- GitHub: [@mayur8-00](https://github.com/mayur8-00)
- Project: [SmartInvoice-AI](https://github.com/mayur8-00/SmartInvoice-AI)

---

<div align="center">

**Built with Python, Django, OCR and Generative AI.**

</div>
