from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import os

app = Flask(__name__)
app.secret_key = 'foodbridge-secret-key-change-in-production'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///foodbridge.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# ─── Email Config (update with your credentials) ───────────────────────────
EMAIL_HOST = 'smtp.gmail.com'
EMAIL_PORT = 587
EMAIL_USER = 'your_email@gmail.com'       # <-- Change this
EMAIL_PASS = 'your_app_password'           # <-- Change this (use App Password for Gmail)

db = SQLAlchemy(app)

# ─── Models ────────────────────────────────────────────────────────────────

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    organization_name = db.Column(db.String(150), unique=True, nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    location_text = db.Column(db.String(255), nullable=True)
    user_type = db.Column(db.String(10), nullable=False)  # 'Donor' or 'NGO'
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    donations = db.relationship('Donation', backref='donor', lazy=True, foreign_keys='Donation.donor_id')

class Donation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    donor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    food_type = db.Column(db.String(150), nullable=False)
    quantity = db.Column(db.String(100), nullable=False)
    expiry_time = db.Column(db.String(100), nullable=False)
    pickup_location = db.Column(db.String(255), nullable=False)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    status = db.Column(db.String(20), default='available')  # available, collected
    collected_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# ─── Helpers ───────────────────────────────────────────────────────────────

def send_login_email(user_email, user_name):
    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = 'FoodBridge Login Confirmation'
        msg['From'] = EMAIL_USER
        msg['To'] = user_email

        html_body = f"""
        <html><body style="font-family:Arial,sans-serif;background:#0d1117;color:#e6edf3;padding:30px;">
          <div style="max-width:600px;margin:0 auto;background:#161b22;border:1px solid #30363d;border-radius:12px;padding:30px;">
            <h2 style="color:#00d4aa;">🌿 FoodBridge</h2>
            <p>Hello <strong>{user_name}</strong>,</p>
            <p>You have successfully logged into the <strong>FoodBridge</strong> platform.</p>
            <p>Thank you for helping reduce food waste and support the community.</p>
            <hr style="border-color:#30363d;">
            <p style="color:#8b949e;">– FoodBridge Team</p>
          </div>
        </body></html>
        """
        msg.attach(MIMEText(html_body, 'html'))

        with smtplib.SMTP(EMAIL_HOST, EMAIL_PORT) as server:
            server.starttls()
            server.login(EMAIL_USER, EMAIL_PASS)
            server.sendmail(EMAIL_USER, user_email, msg.as_string())
    except Exception as e:
        print(f"Email error: {e}")

# ─── Routes ────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        org_name = request.form.get('organization_name', '').strip()
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '').strip()
        location_text = request.form.get('location_text', '').strip()
        user_type = request.form.get('user_type', '')
        lat = request.form.get('latitude')
        lng = request.form.get('longitude')

        # Validation
        if not all([org_name, username, email, password, user_type]):
            flash('All fields are required.', 'danger')
            return render_template('register.html')

        if User.query.filter_by(username=username).first():
            flash('Username already exists. Please choose another.', 'danger')
            return render_template('register.html')

        if User.query.filter_by(organization_name=org_name).first():
            flash('Organization already registered.', 'danger')
            return render_template('register.html')

        if '@' not in email or '.' not in email.split('@')[-1]:
            flash('Invalid email format.', 'danger')
            return render_template('register.html')

        new_user = User(
            organization_name=org_name,
            username=username,
            email=email,
            password_hash=generate_password_hash(password),
            location_text=location_text,
            latitude=float(lat) if lat else None,
            longitude=float(lng) if lng else None,
            user_type=user_type
        )
        db.session.add(new_user)
        db.session.commit()
        flash('Registration successful! Please log in.', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            session['user_id'] = user.id
            session['username'] = user.username
            session['user_type'] = user.user_type
            session['org_name'] = user.organization_name
            send_login_email(user.email, user.organization_name)
            flash(f'Welcome back, {user.organization_name}!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password.', 'danger')

    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    user = User.query.get(session['user_id'])
    if user.user_type == 'Donor':
        my_donations = Donation.query.filter_by(donor_id=user.id).order_by(Donation.created_at.desc()).all()
        return render_template('donor_dashboard.html', user=user, donations=my_donations)
    else:
        available = Donation.query.filter_by(status='available').order_by(Donation.created_at.desc()).all()
        collected = Donation.query.filter_by(status='collected', collected_by=user.id).order_by(Donation.created_at.desc()).all()
        return render_template('ngo_dashboard.html', user=user, available=available, collected=collected)

@app.route('/add_donation', methods=['POST'])
def add_donation():
    if 'user_id' not in session or session['user_type'] != 'Donor':
        return redirect(url_for('login'))
    food_type = request.form.get('food_type', '').strip()
    quantity = request.form.get('quantity', '').strip()
    expiry_time = request.form.get('expiry_time', '').strip()
    pickup_location = request.form.get('pickup_location', '').strip()
    lat = request.form.get('latitude')
    lng = request.form.get('longitude')

    if not all([food_type, quantity, expiry_time, pickup_location]):
        flash('All donation fields are required.', 'danger')
        return redirect(url_for('dashboard'))

    donation = Donation(
        donor_id=session['user_id'],
        food_type=food_type,
        quantity=quantity,
        expiry_time=expiry_time,
        pickup_location=pickup_location,
        latitude=float(lat) if lat else None,
        longitude=float(lng) if lng else None,
        status='available'
    )
    db.session.add(donation)
    db.session.commit()
    flash('Donation listed successfully!', 'success')
    return redirect(url_for('dashboard'))

@app.route('/collect/<int:donation_id>', methods=['POST'])
def collect_donation(donation_id):
    if 'user_id' not in session or session['user_type'] != 'NGO':
        return redirect(url_for('login'))
    donation = Donation.query.get_or_404(donation_id)
    if donation.status == 'available':
        donation.status = 'collected'
        donation.collected_by = session['user_id']
        db.session.commit()
        flash('Donation marked as collected!', 'success')
    return redirect(url_for('dashboard'))

@app.route('/api/donations')
def api_donations():
    donations = Donation.query.filter_by(status='available').all()
    result = []
    for d in donations:
        donor = User.query.get(d.donor_id)
        result.append({
            'id': d.id,
            'food_type': d.food_type,
            'quantity': d.quantity,
            'expiry_time': d.expiry_time,
            'pickup_location': d.pickup_location,
            'donor': donor.organization_name if donor else 'Unknown',
            'lat': d.latitude,
            'lng': d.longitude,
            'created_at': d.created_at.strftime('%Y-%m-%d %H:%M')
        })
    return jsonify(result)

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)
