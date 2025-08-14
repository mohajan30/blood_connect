from flask import Flask, render_template, request, redirect, url_for, session, flash, make_response, jsonify
import mysql.connector
from mysql.connector.pooling import MySQLConnectionPool
from functools import wraps
from datetime import datetime
from math import radians, sin, cos, sqrt, atan2

app = Flask(__name__)
app.secret_key = 'your_secure_secret_key'  # Replace with environment variable in production

# MySQL Configuration with Connection Pool
db_config = {
    'host': 'localhost',
    'user': 'root',
    'password': 'Cristerblister30',
    'database': 'blood_connect'
}
connection_pool = MySQLConnectionPool(pool_name="blood_connect_pool", pool_size=5, **db_config)

# Blood type compatibility matrix (corrected)
COMPATIBILITY = {
    'A+': ['A+', 'A-', 'O+', 'O-'],
    'A-': ['A-', 'O-'],
    'B+': ['B+', 'B-', 'O+', 'O-'],
    'B-': ['B-', 'O-'],
    'AB+': ['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-'],  # Universal recipient
    'AB-': ['A-', 'B-', 'AB-', 'O-'],
    'O+': ['O+', 'O-'],
    'O-': ['O-']
}

# Database Connection
def get_db_connection():
    try:
        return connection_pool.get_connection()
    except mysql.connector.Error as err:
        flash(f"Database connection error: {str(err)}", 'error')
        raise

# No-cache decorator
def no_cache(view):
    @wraps(view)
    def no_cache_view(*args, **kwargs):
        response = make_response(view(*args, **kwargs))
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, post-check=0, pre-check=0, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '-1'
        return response
    return no_cache_view

# Date formatting filter
@app.template_filter('datetimeformat')
def datetimeformat(value, format='%Y-%m-%d'):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.strftime(format)

# Login required decorator
def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'error')
            return redirect(url_for('login'))
        return view(*args, **kwargs)
    return wrapped_view

# Haversine formula for distance calculation
def haversine(lat1, lon1, lat2, lon2):
    R = 6371  # Earth's radius in km
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat/2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon/2)**2
    c = 2 * atan2(sqrt(a), sqrt(1-a))
    return R * c

# Donor matching function (simplified)
def match_donors(request_id, blood_group, hospital_lat, hospital_lon, urgency, conn):
    cursor = conn.cursor(dictionary=True)
    
    # Validate blood group
    valid_blood_groups = ['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-']
    if blood_group not in valid_blood_groups:
        flash(f"Invalid blood group: {blood_group}", 'error')
        return []
    
    # Get compatible blood types
    compatible_types = COMPATIBILITY.get(blood_group, [blood_group])
    print(f"Requested blood group: {blood_group}, Compatible types: {compatible_types}")  # Debugging
    
    # Generate placeholders for IN clause
    placeholders = ','.join(['%s'] * len(compatible_types))
    query = f"""
        SELECT id, name, blood_group, latitude, longitude
        FROM users 
        WHERE blood_group IN ({placeholders}) 
        AND user_type = 'Donor' 
        AND is_active = TRUE
    """
    
    try:
        cursor.execute(query, compatible_types)
        donors = cursor.fetchall()
        print(f"Found {len(donors)} compatible donors: {[d['name'] for d in donors]}")  # Debugging
    except mysql.connector.Error as err:
        flash(f"Database error in donor matching: {str(err)}", 'error')
        return []
    
    donor_scores = []
    for donor in donors:
        donor_lat = donor['latitude'] or 0
        donor_lon = donor['longitude'] or 0
        distance = haversine(hospital_lat, hospital_lon, donor_lat, donor_lon)
        
        urgency_weight = {'Normal': 1.0, 'Urgent': 1.5, 'Critical': 2.0}.get(urgency, 1.0)
        distance_score = 1 / (distance + 1)
        score = (distance_score * 0.7 + urgency_weight * 0.3) * 100  # Simplified scoring
        
        donor_scores.append({
            'donor_id': donor['id'],
            'name': donor['name'],
            'blood_group': donor['blood_group'],
            'distance': distance,
            'score': score
        })
    
    donor_scores.sort(key=lambda x: x['score'], reverse=True)
    
    # Store top 3 matches
    try:
        for donor in donor_scores[:3]:
            cursor.execute("""
                INSERT INTO donor_matches (request_id, donor_id, score, distance)
                VALUES (%s, %s, %s, %s)
            """, (request_id, donor['donor_id'], donor['score'], donor['distance']))
        conn.commit()
        print(f"Stored {min(len(donor_scores), 3)} matches for request_id {request_id}")  # Debugging
    except mysql.connector.Error as err:
        flash(f"Error storing donor matches: {str(err)}", 'error')
    
    cursor.close()
    return donor_scores[:3]

# Notify matched donors
def notify_matched_donors(request_id, donor_scores, requester_name, requester_phone, blood_group, hospital, required_date, conn):
    cursor = conn.cursor()
    notification_message = (
        f"URGENT: {requester_name} needs {blood_group} blood at {hospital}. "
        f"Contact: {requester_phone}. Needed by: {required_date}"
    )
    
    try:
        for donor in donor_scores:
            cursor.execute("""
                INSERT INTO notifications (user_id, request_id, message)
                VALUES (%s, %s, %s)
            """, (donor['donor_id'], request_id, notification_message))
        conn.commit()
        print(f"Sent notifications to {len(donor_scores)} donors for request_id {request_id}")  # Debugging
    except mysql.connector.Error as err:
        flash(f"Error sending notifications: {str(err)}", 'error')
    
    cursor.close()

# Home Route
@app.route('/')
def home():
    return render_template('home.html')

# Login Route (plain text passwords)
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['loginEmail']
        password = request.form['loginPassword']

        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
            user = cursor.fetchone()
        finally:
            cursor.close()
            conn.close()

        if user and user['password'] == password:
            session['user_id'] = user['id']
            session['user_type'] = user['user_type']
            if user['user_type'] == 'Admin':
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('user_dashboard'))
        
        flash('Invalid email or password', 'error')
        return render_template('login.html')
    
    return render_template('login.html')

# Registration Route (plain text passwords)
@app.route('/register', methods=['POST'])
def register():
    try:
        name = request.form['registerName']
        email = request.form['registerEmail']
        password = request.form['registerPassword']
        phone = request.form['registerPhone']
        dob = request.form['registerDOB']
        gender = request.form['registerGender']
        blood_group = request.form['registerBloodGroup']
        address = request.form['address']
        user_type = request.form['registerUserType']
        latitude = float(request.form.get('latitude', 0))
        longitude = float(request.form.get('longitude', 0))
    except (KeyError, ValueError) as e:
        flash(f"Missing or invalid field: {str(e)}", 'error')
        return render_template('login.html', show_register=True)

    if not all([name, email, password, phone, dob, gender, blood_group, address, user_type]):
        flash('All fields are required', 'error')
        return render_template('login.html', show_register=True)

    if not email.endswith('@iiuc.ac.bd'):
        flash('Only IIUC emails allowed', 'error')
        return render_template('login.html', show_register=True)

    valid_blood_groups = ['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-']
    if blood_group not in valid_blood_groups:
        flash('Invalid blood group', 'error')
        return render_template('login.html', show_register=True)

    if not phone.isdigit() or len(phone) != 11:
        flash('Phone number must be 11 digits', 'error')
        return render_template('login.html', show_register=True)

    if latitude < -90 or latitude > 90 or longitude < -180 or longitude > 180:
        flash('Invalid latitude or longitude', 'error')
        return render_template('login.html', show_register=True)

    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        query = """
            INSERT INTO users (name, email, password, phone, dob, gender, blood_group, address, user_type, latitude, longitude)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        cursor.execute(query, (name, email, password, phone, dob, gender, blood_group, address, user_type, latitude, longitude))
        conn.commit()
        cursor.close()
        conn.close()

        flash('Registration successful! Please log in.', 'success')
        return redirect(url_for('login'))
    except mysql.connector.Error as err:
        flash(str(err), 'error')
        return render_template('login.html', show_register=True)

# Logout Route
@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    response = make_response(redirect(url_for('home')))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, post-check=0, pre-check=0, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '-1'
    return response

# User Dashboard
@app.route('/dashboard')
@login_required
@no_cache
def user_dashboard():
    if session.get('user_type') == 'Admin':
        return redirect(url_for('admin_dashboard'))
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    
    cursor.execute("SELECT * FROM users WHERE id = %s", (session['user_id'],))
    user = cursor.fetchone()
    
    cursor.execute("SELECT * FROM requests WHERE user_id = %s", (session['user_id'],))
    requests = cursor.fetchall()
    
    cursor.execute("""
        SELECT n.*, r.blood_group, r.hospital 
        FROM notifications n
        JOIN requests r ON n.request_id = r.id
        WHERE n.user_id = %s
        ORDER BY n.created_at DESC
    """, (session['user_id'],))
    notifications = cursor.fetchall()
    
    cursor.close()
    conn.close()
    return render_template('dashboard.html', user=user, requests=requests, notifications=notifications)

# Admin Dashboard
@app.route('/adminDash')
@login_required
@no_cache
def admin_dashboard():
    if session.get('user_type') != 'Admin':
        return redirect(url_for('login'))
    
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    
    cursor.execute("SELECT COUNT(*) as total_users FROM users WHERE user_type != 'Admin'")
    total_users = cursor.fetchone()['total_users']
    
    cursor.execute("SELECT COUNT(*) as total_requests FROM requests")
    total_requests = cursor.fetchone()['total_requests']
    
    cursor.execute("SELECT COUNT(*) as active_donors FROM users WHERE user_type = 'Donor' AND is_active = TRUE")
    active_donors = cursor.fetchone()['active_donors']
    
    cursor.execute("SELECT id, name, email, phone, blood_group, user_type, is_active FROM users")
    all_users = cursor.fetchall()
    
    cursor.execute("""
        SELECT r.*, u.name as user_name 
        FROM requests r 
        JOIN users u ON r.user_id = u.id
        ORDER BY r.created_at DESC
    """)
    all_requests = cursor.fetchall()
    
    cursor.close()
    conn.close()
    
    return render_template('adminDash.html', 
                         total_users=total_users,
                         total_requests=total_requests,
                         active_donors=active_donors,
                         all_users=all_users,
                         all_requests=all_requests)

# Find Donor Route
@app.route('/findDonor')
@login_required
@no_cache
def find_donor():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT id, name, blood_group, address FROM users WHERE user_type = 'Donor' AND is_active = TRUE")
    donors = cursor.fetchall()
    cursor.close()
    conn.close()
    return render_template('findDonors.html', donors=donors)

# Request List Route
@app.route('/reqList')
@login_required
@no_cache
def request_list():
    if session.get('user_type') != 'Admin':
        return redirect(url_for('login'))
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT r.*, u.name FROM requests r JOIN users u ON r.user_id = u.id")
    requests = cursor.fetchall()
    cursor.close()
    conn.close()
    return render_template('reqList.html', requests=requests)

# Settings Route
@app.route('/settings', methods=['GET', 'POST'])
@login_required
@no_cache
def settings():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM users WHERE id = %s", (session['user_id'],))
    user = cursor.fetchone()

    if request.method == 'POST':
        name = request.form['editName']
        location = request.form['editLocation']
        contact = request.form['editContactNo']
        latitude = float(request.form.get('editLatitude', user['latitude'] or 0))
        longitude = float(request.form.get('editLongitude', user['longitude'] or 0))

        if contact.isdigit() and len(contact) == 11 and -90 <= latitude <= 90 and -180 <= longitude <= 180:
            cursor.execute("""
                UPDATE users SET name = %s, address = %s, phone = %s, latitude = %s, longitude = %s WHERE id = %s
            """, (name, location, contact, latitude, longitude, session['user_id']))
            conn.commit()
            flash('Settings updated successfully.', 'success')
        else:
            flash('Invalid input for contact, latitude, or longitude.', 'error')

        cursor.execute("SELECT * FROM users WHERE id = %s", (session['user_id'],))
        user = cursor.fetchone()

    cursor.close()
    conn.close()
    return render_template('setting.html', user=user)

# Guide Route
@app.route('/guide')
def guide():
    return render_template('guide.html')

# Why Blood Connect Route
@app.route('/WhyBC')
def why_bc():
    return render_template('WhyBC.html')

# Contact Us Route
@app.route('/contact')
def contact():
    return render_template('contact.html')

# Request Blood Route
@app.route('/request_blood', methods=['GET', 'POST'])
@login_required
@no_cache
def request_blood():
    if request.method == 'POST':
        try:
            name = request.form['name']
            contact = request.form['contact']
            blood_group = request.form['blood-group']
            hospital = request.form['hospital']
            hospital_lat = float(request.form['hospital_lat'])
            hospital_lon = float(request.form['hospital_lon'])
            required_date = request.form['date']
            urgency = request.form['urgency']
            notes = request.form.get('notes', '')
        except (KeyError, ValueError):
            flash('All fields are required and must be valid.', 'error')
            return redirect(url_for('request_blood'))

        valid_blood_groups = ['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-']
        if blood_group not in valid_blood_groups:
            flash('Invalid blood group.', 'error')
            return redirect(url_for('request_blood'))

        if not contact.isdigit() or len(contact) != 11:
            flash('Contact number must be 11 digits.', 'error')
            return redirect(url_for('request_blood'))

        if hospital_lat < -90 or hospital_lat > 90 or hospital_lon < -180 or hospital_lon > 180:
            flash('Invalid latitude or longitude.', 'error')
            return redirect(url_for('request_blood'))

        try:
            required_date_dt = datetime.strptime(required_date, '%Y-%m-%d')
            if required_date_dt.date() < datetime.now().date():
                flash('Required date cannot be in the past.', 'error')
                return redirect(url_for('request_blood'))
        except ValueError:
            flash('Invalid date format.', 'error')
            return redirect(url_for('request_blood'))

        if urgency not in ['Normal', 'Urgent', 'Critical']:
            flash('Invalid urgency level.', 'error')
            return redirect(url_for('request_blood'))

        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        try:
            query = """
                INSERT INTO requests (user_id, blood_group, hospital, required_date, urgency, notes, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'Approved')
            """
            cursor.execute(query, (session['user_id'], blood_group, hospital, required_date, urgency, notes))
            request_id = cursor.lastrowid
            
            cursor.execute("SELECT name, phone FROM users WHERE id = %s", (session['user_id'],))
            requester = cursor.fetchone()
            requester_name, requester_phone = requester['name'], requester['phone']
            
            donor_scores = match_donors(request_id, blood_group, hospital_lat, hospital_lon, urgency, conn)
            notify_matched_donors(request_id, donor_scores, requester_name, requester_phone, blood_group, hospital, required_date, conn)
            
            conn.commit()
        except mysql.connector.Error as err:
            flash(f"Database error: {str(err)}", 'error')
            return redirect(url_for('request_blood'))
        finally:
            cursor.close()
            conn.close()
        
        flash('Blood request submitted! Top matching donors have been notified.', 'success')
        return redirect(url_for('user_dashboard'))
    
    today = datetime.now().strftime('%Y-%m-%d')
    return render_template('request_blood.html', today=today)

# Mark Notifications Read
@app.route('/mark_notifications_read', methods=['POST'])
@login_required
def mark_notifications_read():
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            UPDATE notifications 
            SET is_read = TRUE 
            WHERE user_id = %s AND is_read = FALSE
        """, (session['user_id'],))
        conn.commit()
    except mysql.connector.Error as err:
        flash(f"Database error: {str(err)}", 'error')
    finally:
        cursor.close()
        conn.close()
    return jsonify({'success': True})

# Check Notifications (fixed: TypeError)
@app.route('/check_notifications')
@login_required
def check_notifications():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT COUNT(*) as unread_count 
            FROM notifications 
            WHERE user_id = %s AND is_read = FALSE
        """, (session['user_id'],))
        result = cursor.fetchone()
        has_unread = result['unread_count'] > 0
    except mysql.connector.Error as err:
        flash(f"Database error: {str(err)}", 'error')
        has_unread = False
    finally:
        cursor.close()
        conn.close()
    return jsonify({'hasUnread': has_unread})

if __name__ == '__main__':
    app.run(debug=True)