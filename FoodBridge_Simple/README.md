# 🌿 FoodBridge – Community Food Waste Management System

A full-stack web application connecting **food donors** (restaurants, hostels, households) with **NGOs** that distribute food to people in need.

---

## 📁 Project Structure

```
foodbridge/
├── app.py                    ← Main Flask application (all routes, models, logic)
├── requirements.txt          ← Python dependencies
├── foodbridge.db             ← SQLite database (auto-created on first run)
└── templates/
    ├── base.html             ← Shared layout (navbar, flash messages, styles)
    ├── login.html            ← Login page
    ├── register.html         ← Registration page with live geolocation
    ├── donor_dashboard.html  ← Donor view (add & manage donations)
    └── ngo_dashboard.html    ← NGO view (browse & collect donations)
```

---

## ⚙️ Setup & Installation

### 1. Install Python 3.8+
Download from https://python.org

### 2. Install dependencies
```bash
cd foodbridge
pip install -r requirements.txt
```

### 3. Configure Email (Optional)
Edit `app.py` and update these lines near the top:
```python
EMAIL_USER = 'your_email@gmail.com'   # Your Gmail address
EMAIL_PASS = 'your_app_password'       # Gmail App Password (not your regular password)
```

**To create a Gmail App Password:**
1. Go to Google Account → Security → 2-Step Verification (must be enabled)
2. Go to App passwords → Create one for "Mail"
3. Use that 16-character password in `EMAIL_PASS`

If you skip email setup, login still works — email confirmation just won't send.

### 4. Run the app
```bash
python app.py
```

### 5. Open in browser
```
http://localhost:5000
```

---

## 🔧 Features

| Feature | Description |
|---------|-------------|
| **Registration** | Register as Donor or NGO with org name, email, username, password, location |
| **Unique Validation** | Username and organization name must be unique — clear error messages shown |
| **Live Geolocation** | Browser Geolocation API auto-fills location on registration |
| **Password Hashing** | Werkzeug's `generate_password_hash` secures all passwords |
| **Login System** | Username + password login with session management |
| **Email Confirmation** | SMTP email sent on every successful login |
| **Donor Dashboard** | Add donations (food type, quantity, expiry, pickup location) |
| **NGO Dashboard** | Browse available donations, mark as collected |
| **Statistics** | Both dashboards show summary stats |
| **Dark Techy UI** | Full Bootstrap 5 + custom dark theme |

---

## 🗄️ Database Schema

### Users Table
| Column | Type | Notes |
|--------|------|-------|
| id | Integer | Primary key |
| organization_name | String | Unique |
| username | String | Unique |
| email | String | |
| password_hash | String | Hashed with Werkzeug |
| latitude | Float | From Geolocation API |
| longitude | Float | From Geolocation API |
| location_text | String | Human-readable location |
| user_type | String | 'Donor' or 'NGO' |
| created_at | DateTime | Auto-set |

### Donations Table
| Column | Type | Notes |
|--------|------|-------|
| id | Integer | Primary key |
| donor_id | Integer | Foreign key → User |
| food_type | String | |
| quantity | String | |
| expiry_time | String | |
| pickup_location | String | |
| latitude | Float | |
| longitude | Float | |
| status | String | 'available' or 'collected' |
| collected_by | Integer | Foreign key → User (NGO) |
| created_at | DateTime | Auto-set |

---

## 🔌 API Endpoint

```
GET /api/donations
```
Returns JSON list of all available donations (useful for integrations or map features).

---

## ➕ How to Add New Features

### Add a new page:
1. Create `templates/your_page.html` extending `base.html`
2. Add a route in `app.py`:
   ```python
   @app.route('/your-route')
   def your_view():
       return render_template('your_page.html')
   ```

### Add a new database field:
1. Add the column to the model in `app.py`
2. Delete `foodbridge.db` and restart (or use Flask-Migrate for production)

### Add a new form field:
1. Add it to the HTML form in the template
2. Read it in the route: `request.form.get('field_name')`

---

## 🛡️ Security Notes for Production

- Change `app.secret_key` to a long random string
- Set `debug=False` in `app.run()`
- Use environment variables for email credentials
- Add CSRF protection (Flask-WTF)
- Use HTTPS

---

## 🤝 Contributing

Built with ❤️ to reduce food waste and support communities.
