# Retention Analytics Agent — Executive HR & OB Dashboard

A zero-setup People Analytics & Retention Strategy application designed for MBA / HR students. Grounded in `WA_Fn-UseC_-HR-Employee-Attrition.csv` (1,470 raw records normalized into a 300-record 2023–2026 HR cohort), it includes an **Embedded System Prompt & CSV Knowledge Base** so the AI Retention Agent works even when disconnected from any external API or backend database.

---

## Option 1: Host Directly on GitHub Pages (Zero Coding / Browser Drag-and-Drop)

> **Note:** If `git` is not installed on your computer, you do **not** need Git commands! You can upload straight from your browser in 2 minutes:

1. **Create a GitHub Repository:** Go to [github.com/new](https://github.com/new), name it (for example `retention-analytics-agent`), keep it **Public**, and click **Create repository**.
2. **Upload All Project Files:** Click **uploading an existing file** on GitHub, drag all files from this folder (`index.html`, `static_data.js`, `.nojekyll`, `.gitignore`, `WA_Fn-UseC_-HR-Employee-Attrition.csv`, `hr_retention.db`, `app.py`, `setup_db.py`, `requirements.txt`, `Start_Retention_App.bat`, `Start_Retention_App.command`, `HOW_TO_USE.txt`, `README.md`), and click **Commit changes**.
3. **Turn On GitHub Pages:**
   - Open your repository's **Settings** tab -> click **Pages** in the left sidebar.
   - Under **Build and deployment -> Source**, select **Deploy from a branch**.
   - Select Branch **`main`** and folder **`/ (root)`**, then click **Save**.
4. **Share Your Live Link:** Wait ~1–2 minutes and refresh the **Pages** screen. GitHub will show your live shareable URL:
   `https://<your-github-username>.github.io/retention-analytics-agent/`

---

## Option 2: Push via Git CLI (If Git is Installed)

```bash
git init
git add .
git commit -m "Initial commit: Retention Analytics Agent with CSV Knowledge Base"
git branch -M main
git remote add origin https://github.com/<your-username>/retention-analytics-agent.git
git push -u origin main
```
Then enable **Settings -> Pages -> Deploy from a branch (`main` / `/ (root)`)**.

---

## Option 3: Run Locally (Windows / Mac One-Click Launcher)
- **Windows:** Double-click `Start_Retention_App.bat`
- **Mac:** Double-click `Start_Retention_App.command`

If you swap in a different Kaggle CSV (`WA_Fn-UseC_-HR-Employee-Attrition.csv` or `hr_300.csv`), refresh both the SQLite database and GitHub Pages snapshot with:
```bash
python setup_db.py
python app.py --export-static
```
