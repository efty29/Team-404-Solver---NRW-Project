# টিমের জন্য দ্রুত গাইড (বাংলা)

## ১. চালানো (Windows, Docker ছাড়া)
1. ZIP আনজিপ করো, যেমন `D:\NRW_404Solver`।
2. ফোল্ডারে ডাবল-ক্লিক করো `run.bat`। প্রথমবার প্যাকেজ ইনস্টল হতে ২-৫ মিনিট লাগবে।
3. দুইটা কালো উইন্ডো খুলবে (API আর UI)। ব্রাউজারে খোলো:
   - UI: http://127.0.0.1:8501
   - API ডক: http://127.0.0.1:8000/docs
4. Python 3.14-এ কোনো প্যাকেজ ইনস্টল না হলে Python 3.12 ইনস্টল করে নাও। তারপর `py -3.12 -m venv .venv` চালাও, আবার `run.bat` চালাও।

Docker থাকলে: `docker compose up --build`

## লগইন
- **Admin:** `admin@nrw.gov.bd` / `Admin@2026`। এটা দিয়ে কন্ট্রোল রুমের পুরো সাইট খোলে।
- **User (নাগরিক):** `user@nrw.demo` / `User@2026`। এটা দিয়ে অভিযোগ পোর্টাল খোলে।

ইউজার অভিযোগ জমা দিলে Admin-এর **Citizen portal** ট্যাবে সেটা দেখা যাবে। সেখান থেকে দুটো কাজ করা যায়:
- CSV ডাউনলোড করা যায়।
- **Ingest pending** চাপলে অভিযোগগুলো ranking-এ ঢুকে যায়।

## ২. জাজদের সামনে দেখানোর ক্রম
`docs/DEMO_SCRIPT.md` ফলো করো।

- **B এবং C অবশ্যই প্র্যাকটিস করবে**, কারণ জাজ এই দুটোর একটা বেছে নেবে।
- প্রতিটা সিনারিওর আগে Scenarios ট্যাবে **Reset to baseline** চাপবে।

## ৩. টার্মিনালে প্রমাণ দেখানো
```
.venv\Scripts\activate
pytest -q                       (15 passed)
python validate.py              (19/19 checks → docs\VALIDATION.md)
python loadtest\run_loadtest.py --users 25 --duration 30
```
লোড টেস্ট API চালু থাকা অবস্থায় চালাবে। শেষে UI থেকে Reset চাপবে।

## ৪. জাজ প্রশ্ন করলে মূল কথা
- **মডেল কী?** চারটা রোল:
  - Temporal: robust z-score, CUSUM, IsolationForest, আর billing ও demand detector।
  - Hydraulic: pressure ও work order।
  - Reports NLP: বাংলা/ইংরেজি/বাংলিশ, TF-IDF dedup।
  - Impact: MCDA।
  - তারপর fusion policy সবকিছু একসাথে মিলিয়ে ranking করে।
- **Supervised ML কেন না?** লেবেল মাত্র ৮টা। ট্রেন করলে overfit হতো, আর সৎভাবে যাচাই করা যেত না।
- **ground_truth_tag কোথায় ব্যবহার হয়?** শুধু `validate.py`-তে, ranking-এ কখনো না। এর টেস্টও আছে।
- **Confidence কমে কখন?** stale feed হলে সর্বোচ্চ ০.৬, offline হলে ০.৫, শুধু রিপোর্ট থাকলে ০.৫৫। প্রতিটা ক্ষেত্রে review_required দেখায়।
- **Auto-dispatch হয়?** কখনো না। review-required কেসে reviewer-এর নাম ছাড়া ফিল্ড ক্রু assign করা যায় না।
- **Generated history সৎ কি?** হ্যাঁ। প্রতিটা generated সারি `source=generated` দিয়ে চিহ্নিত, আর UI-তে আলাদা করে দেখায়। Validation রিপোর্টে লেখা আছে যে synthetic study-র সংখ্যা আশাবাদী upper bound।
- **AI ব্যবহার?** `docs/RESPONSIBLE_DESIGN.md`-এ ঘোষণা দেওয়া আছে। জিজ্ঞেস করলে সৎভাবে বলবে।
