from flask import Flask, render_template, request, jsonify, session, redirect, url_for, Response, send_from_directory
import sqlite3
import os
import base64
import csv
import io
import math
import numpy as np
import cv2
import json
from datetime import datetime, timedelta

app = Flask(__name__)
app.secret_key = 'your_secret_key_here' # مفتاح سري لتشفير الجلسة (غيره في الإنتاج)

# إعدادات المشرف (يمكن نقلها لملف تكوين أو قاعدة بيانات لاحقاً)
ADMIN_USERNAME = 'admin'
ADMIN_PASSWORD = 'password123'

# إعدادات الموقع الجغرافي للشركة (سيتم تحميلها من قاعدة البيانات)
# OFFICE_LAT = 24.7136 
# OFFICE_LON = 46.6753
# ALLOWED_RADIUS_METERS = 500

def get_settings():
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM settings LIMIT 1")
    settings = c.fetchone()
    conn.close()
    if settings:
        return dict(settings)
    return {
        'company_name': 'نظام الحضور الذكي',
        'office_lat': 24.7136,
        'office_lon': 46.6753,
        'allowed_radius': 500,
        'face_detection_enabled': 1
    }

def calculate_distance(lat1, lon1, lat2, lon2):
    R = 6371000 # نصف قطر الأرض بالمتر
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

# إعداد مجلد حفظ الصور
UPLOAD_FOLDER = 'static/uploads'
if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

def compare_faces_histogram(img1_path, img2_cv2):
    """
    مقارنة بسيطة بين صورتين باستخدام Histogram Comparison.
    هذه الطريقة ليست دقيقة جداً للوجوه ولكنها بديل خفيف عن المكتبات المعقدة.
    """
    try:
        if not os.path.exists(img1_path):
            return 0.0
            
        img1 = cv2.imread(img1_path)
        if img1 is None:
            return 0.0
            
        # تحويل الصور إلى HSV لتحسين المقارنة
        hsv1 = cv2.cvtColor(img1, cv2.COLOR_BGR2HSV)
        hsv2 = cv2.cvtColor(img2_cv2, cv2.COLOR_BGR2HSV)
        
        # حساب الهستوجرام
        hist1 = cv2.calcHist([hsv1], [0, 1], None, [180, 256], [0, 180, 0, 256])
        cv2.normalize(hist1, hist1, 0, 1, cv2.NORM_MINMAX)
        
        hist2 = cv2.calcHist([hsv2], [0, 1], None, [180, 256], [0, 180, 0, 256])
        cv2.normalize(hist2, hist2, 0, 1, cv2.NORM_MINMAX)
        
        # مقارنة الهستوجرام (Correlation)
        # النتيجة 1 تعني تطابق تام، 0 تعني اختلاف تام
        similarity = cv2.compareHist(hist1, hist2, cv2.HISTCMP_CORREL)
        return similarity
    except Exception as e:
        print(f"Comparison error: {e}")
        return 0.0

# إنشاء قاعدة البيانات والجدول إذا لم تكن موجودة
def init_db():
    conn = sqlite3.connect('attendance.db')
    c = conn.cursor()
    # التأكد من وجود الجدول
    c.execute('''
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employee_name TEXT,
            timestamp DATETIME,
            latitude REAL,
            longitude REAL,
            image_path TEXT,
            status TEXT,
            type TEXT
        )
    ''')
    
    # جدول الإعدادات
    c.execute('''
        CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT DEFAULT 'نظام الحضور الذكي',
            office_lat REAL DEFAULT 24.7136,
            office_lon REAL DEFAULT 46.6753,
            allowed_radius INTEGER DEFAULT 500,
            face_detection_enabled INTEGER DEFAULT 1
        )
    ''')
    
    # إدراج إعدادات افتراضية إذا لم تكن موجودة
    c.execute("SELECT count(*) FROM settings")
    if c.fetchone()[0] == 0:
        c.execute("INSERT INTO settings (company_name, office_lat, office_lon, allowed_radius, face_detection_enabled) VALUES (?, ?, ?, ?, ?)",
                  ('نظام الحضور الذكي', 24.7136, 46.6753, 500, 1))
    
    # محاولة إضافة عمود status و type إذا لم يكونا موجودين
    try:
        c.execute("ALTER TABLE logs ADD COLUMN status TEXT")
    except sqlite3.OperationalError:
        pass 
 

    try:
        c.execute("ALTER TABLE logs ADD COLUMN type TEXT")
    except sqlite3.OperationalError:
        pass
        
    # جدول الموظفين
    c.execute('''
        CREATE TABLE IF NOT EXISTS employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            emp_id TEXT UNIQUE,
            name TEXT,
            job_title TEXT,
            photo_path TEXT,
            pin_code TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # محاولة إضافة عمود pin_code إذا لم يكن موجوداً
    try:
        c.execute("ALTER TABLE employees ADD COLUMN pin_code TEXT")
    except sqlite3.OperationalError:
        pass
    
    # محاولة إضافة عمود shift_id إذا لم يكن موجوداً
    try:
        c.execute("ALTER TABLE employees ADD COLUMN shift_id INTEGER")
    except sqlite3.OperationalError:
        pass

    # جدول المواقع/الفروع
    c.execute('''
        CREATE TABLE IF NOT EXISTS locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            branch_number TEXT UNIQUE,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            radius INTEGER DEFAULT 100,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # جدول الورديات
    c.execute('''
        CREATE TABLE IF NOT EXISTS shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            grace_period INTEGER DEFAULT 15,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
        
    conn.commit()
    conn.close()

init_db()

@app.route('/manifest.json')
def manifest():
    return send_from_directory('static', 'manifest.json')

@app.route('/sw.js')
def service_worker():
    return send_from_directory('static', 'sw.js')

@app.route('/')
def index():
    print("Request received for index page")
    settings = get_settings()
    
    # جلب قائمة الموظفين
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT name, emp_id, photo_path FROM employees ORDER BY name")
    employees = c.fetchall()
    conn.close()
    
    return render_template('index.html', company_name=settings['company_name'], employees=employees)

@app.route('/settings', methods=['GET', 'POST'])
def settings():
    if not session.get('logged_in'):
        return redirect(url_for('login'))
    
    message = None
    if request.method == 'POST':
        company_name = request.form['company_name']
        office_lat = request.form['office_lat']
        office_lon = request.form['office_lon']
        allowed_radius = request.form['allowed_radius']
        face_detection_enabled = 1 if 'face_detection_enabled' in request.form else 0
        
        conn = sqlite3.connect('attendance.db')
        c = conn.cursor()
        c.execute("""
            UPDATE settings 
            SET company_name=?, office_lat=?, office_lon=?, allowed_radius=?, face_detection_enabled=?
            WHERE id=(SELECT id FROM settings LIMIT 1)
        """, (company_name, office_lat, office_lon, allowed_radius, face_detection_enabled))
        conn.commit()
        conn.close()
        message = "تم حفظ الإعدادات بنجاح!"

    current_settings = get_settings()
    return render_template('settings.html', settings=current_settings, message=message)

@app.route('/shifts', methods=['GET', 'POST'])
def shifts():
    if not session.get('logged_in'):
        return redirect(url_for('login'))
    
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    message = None
    error = None
    
    if request.method == 'POST':
        try:
            name = request.form['name']
            start_time = request.form['start_time']
            end_time = request.form['end_time']
            grace_period = request.form['grace_period']
            
            c.execute("INSERT INTO shifts (name, start_time, end_time, grace_period) VALUES (?, ?, ?, ?)",
                      (name, start_time, end_time, grace_period))
            conn.commit()
            message = "تم إضافة الوردية بنجاح"
        except Exception as e:
            error = f"حدث خطأ: {str(e)}"
            
    c.execute("SELECT * FROM shifts ORDER BY name")
    shifts_list = c.fetchall()
    conn.close()
    
    return render_template('shifts.html', shifts=shifts_list, message=message, error=error)

@app.route('/shifts/delete/<int:id>')
def delete_shift(id):
    if not session.get('logged_in'):
        return redirect(url_for('login'))
        
    conn = sqlite3.connect('attendance.db')
    c = conn.cursor()
    c.execute("DELETE FROM shifts WHERE id=?", (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('shifts'))

@app.route('/dashboard')
def dashboard():
    if not session.get('logged_in'):
        return redirect(url_for('login'))
        
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    today = datetime.now().strftime('%Y-%m-%d')
    
    # 1. إحصائيات الحضور اليومي
    c.execute("SELECT COUNT(DISTINCT employee_name) FROM logs WHERE date(timestamp) = ? AND type='Check-in'", (today,))
    present_count = c.fetchone()[0]
    
    # 2. إحصائيات التأخير
    c.execute("SELECT COUNT(*) FROM logs WHERE date(timestamp) = ? AND status LIKE '%Late%'", (today,))
    late_count = c.fetchone()[0]
    
    # 3. إجمالي الموظفين
    c.execute("SELECT COUNT(*) FROM employees")
    total_employees = c.fetchone()[0]
    
    # 4. الحضور حسب الأيام (للرسم البياني - آخر 7 أيام)
    dates = []
    counts = []
    for i in range(6, -1, -1):
        d = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
        c.execute("SELECT COUNT(DISTINCT employee_name) FROM logs WHERE date(timestamp) = ? AND type='Check-in'", (d,))
        count = c.fetchone()[0]
        dates.append(d)
        counts.append(count)
    
    conn.close()
    
    return render_template('dashboard.html', 
                           present_count=present_count, 
                           late_count=late_count, 
                           total_employees=total_employees,
                           dates=json.dumps(dates),
                           counts=json.dumps(counts))

@app.route('/employees', methods=['GET', 'POST'])
def employees():
    if not session.get('logged_in'):
        return redirect(url_for('login'))
    
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    # جلب الورديات للقائمة المنسدلة
    c.execute("SELECT * FROM shifts")
    shifts = c.fetchall()
    
    message = None
    error = None
    
    if request.method == 'POST':
        try:
            name = request.form['name']
            emp_id = request.form['emp_id']
            job_title = request.form['job_title']
            pin_code = request.form.get('pin_code', '')
            shift_id = request.form.get('shift_id')
            
            # معالجة ملف الصورة
            photo_path = None
            if 'photo' in request.files:
                photo = request.files['photo']
                if photo.filename != '':
                    filename = f"emp_{emp_id}_{datetime.now().strftime('%Y%m%d%H%M%S')}.jpg"
                    filepath = os.path.join(UPLOAD_FOLDER, filename)
                    photo.save(filepath)
                    photo_path = filepath
            
            if photo_path:
                c.execute("INSERT INTO employees (name, emp_id, job_title, photo_path, pin_code, shift_id) VALUES (?, ?, ?, ?, ?, ?)",
                          (name, emp_id, job_title, photo_path, pin_code, shift_id))
                conn.commit()
                message = "تم إضافة الموظف بنجاح"
            else:
                error = "يرجى تحميل صورة الموظف"
        except sqlite3.IntegrityError:
            error = "رقم الموظف موجود مسبقاً"
        except Exception as e:
            error = f"حدث خطأ: {str(e)}"
            
    c.execute("""
        SELECT e.*, s.name as shift_name 
        FROM employees e 
        LEFT JOIN shifts s ON e.shift_id = s.id 
        ORDER BY e.name
    """)
    employees_list = c.fetchall()
    conn.close()
    
    return render_template('employees.html', employees=employees_list, shifts=shifts, message=message, error=error)

@app.route('/employees/edit/<int:id>', methods=['GET', 'POST'])
def edit_employee(id):
    if not session.get('logged_in'):
        return redirect(url_for('login'))
        
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    if request.method == 'POST':
        try:
            name = request.form['name']
            emp_id = request.form['emp_id']
            job_title = request.form['job_title']
            pin_code = request.form.get('pin_code', '')
            shift_id = request.form.get('shift_id')
            if not shift_id: shift_id = None # Handle empty string as None
            
            # معالجة ملف الصورة
            photo_path = None
            if 'photo' in request.files:
                photo = request.files['photo']
                if photo.filename != '':
                    filename = f"emp_{emp_id}_{datetime.now().strftime('%Y%m%d%H%M%S')}.jpg"
                    filepath = os.path.join(UPLOAD_FOLDER, filename)
                    photo.save(filepath)
                    photo_path = filepath
            
            if photo_path:
                c.execute("""UPDATE employees SET name=?, emp_id=?, job_title=?, pin_code=?, shift_id=?, photo_path=? WHERE id=?""",
                          (name, emp_id, job_title, pin_code, shift_id, photo_path, id))
            else:
                 c.execute("""UPDATE employees SET name=?, emp_id=?, job_title=?, pin_code=?, shift_id=? WHERE id=?""",
                          (name, emp_id, job_title, pin_code, shift_id, id))
            
            conn.commit()
            conn.close()
            return redirect(url_for('employees'))
        except Exception as e:
            error = f"حدث خطأ أثناء التحديث: {str(e)}"
            # إعادة تحميل الصفحة مع الخطأ
            c.execute("SELECT * FROM employees WHERE id=?", (id,))
            employee = c.fetchone()
            c.execute("SELECT * FROM shifts")
            shifts = c.fetchall()
            return render_template('edit_employee.html', employee=employee, shifts=shifts, error=error)
            
    
    c.execute("SELECT * FROM employees WHERE id=?", (id,))
    employee = c.fetchone()
    
    c.execute("SELECT * FROM shifts")
    shifts = c.fetchall()
    
    conn.close()
    
    if not employee:
        return redirect(url_for('employees'))
        
    return render_template('edit_employee.html', employee=employee, shifts=shifts)

@app.route('/employees/delete/<int:id>')
def delete_employee(id):
    if not session.get('logged_in'):
        return redirect(url_for('login'))
        
    conn = sqlite3.connect('attendance.db')
    c = conn.cursor()
    c.execute("DELETE FROM employees WHERE id=?", (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('employees'))

@app.route('/locations', methods=['GET', 'POST'])
def locations():
    if not session.get('logged_in'):
        return redirect(url_for('login'))
    
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    message = None
    error = None
    
    if request.method == 'POST':
        try:
            name = request.form['name']
            branch_number = request.form['branch_number']
            latitude = float(request.form['latitude'])
            longitude = float(request.form['longitude'])
            radius = int(request.form['radius'])
            
            c.execute("INSERT INTO locations (name, branch_number, latitude, longitude, radius) VALUES (?, ?, ?, ?, ?)",
                      (name, branch_number, latitude, longitude, radius))
            conn.commit()
            message = "تم إضافة الموقع بنجاح"
        except sqlite3.IntegrityError:
            error = "رقم الفرع موجود مسبقاً"
        except ValueError:
             error = "الرجاء إدخال قيم رقمية صحيحة لخط العرض والطول ونصف القطر"
        except Exception as e:
            error = f"حدث خطأ: {str(e)}"
            
    c.execute("SELECT * FROM locations ORDER BY name")
    locations_list = c.fetchall()
    conn.close()
    
    return render_template('locations.html', locations=locations_list, message=message, error=error)

@app.route('/locations/delete/<int:id>')
def delete_location(id):
    if not session.get('logged_in'):
        return redirect(url_for('login'))
        
    conn = sqlite3.connect('attendance.db')
    c = conn.cursor()
    c.execute("DELETE FROM locations WHERE id=?", (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('locations'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session['logged_in'] = True
            return redirect(url_for('admin'))
        else:
            return render_template('login.html', error="اسم المستخدم أو كلمة المرور غير صحيحة")
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('logged_in', None)
    return redirect(url_for('login'))

@app.route('/admin')
def admin():
    print("Admin route accessed - Loading stats...")
    if not session.get('logged_in'):
        return redirect(url_for('login'))
        
    conn = sqlite3.connect('attendance.db')
    conn.row_factory = sqlite3.Row # للوصول للأعمدة بالاسم
    c = conn.cursor()
    c.execute("SELECT * FROM logs ORDER BY timestamp DESC")
    logs = c.fetchall()
    
    # إحصائيات بسيطة
    c.execute("SELECT COUNT(*) FROM logs WHERE type='Check-in'")
    check_in_count = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM logs WHERE type='Check-out'")
    check_out_count = c.fetchone()[0]
    
    c.execute("SELECT COUNT(*) FROM logs WHERE status LIKE '%Out of Range%'")
    out_of_range_count = c.fetchone()[0]
    
    conn.close()
    return render_template('admin.html', logs=logs, stats={
        'check_in': check_in_count,
        'check_out': check_out_count,
        'out_of_range': out_of_range_count
    })

@app.route('/logs/delete/<int:id>')
def delete_log(id):
    if not session.get('logged_in'):
        return redirect(url_for('login'))
        
    conn = sqlite3.connect('attendance.db')
    c = conn.cursor()
    c.execute("DELETE FROM logs WHERE id=?", (id,))
    conn.commit()
    conn.close()
    return redirect(url_for('admin'))

@app.route('/export_csv')
def export_csv():
    if not session.get('logged_in'):
        return redirect(url_for('login'))

    conn = sqlite3.connect('attendance.db')
    c = conn.cursor()
    c.execute("SELECT * FROM logs ORDER BY timestamp DESC")
    logs = c.fetchall()
    conn.close()

    # إنشاء ملف CSV في الذاكرة
    output = io.StringIO()
    # إضافة BOM لدعم اللغة العربية في Excel
    output.write('\ufeff') 
    writer = csv.writer(output)
    
    # كتابة الترويسة
    writer.writerow(['ID', 'Employee Name', 'Timestamp', 'Latitude', 'Longitude', 'Image Path', 'Status', 'Type'])
    
    # كتابة البيانات
    for log in logs:
        writer.writerow(log)
    
    output.seek(0)
    
    return Response(
        output,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=attendance_logs.csv"}
    )

@app.route('/submit_attendance', methods=['POST'])
def submit_attendance():
    try:
        data = request.json
        employee_name = data.get('name', 'Unknown')
        lat = data.get('lat')
        lon = data.get('lon')
        image_data = data.get('image')
        record_type = data.get('type', 'Check-in') # افتراضياً تسجيل دخول
        pin_input = data.get('pin_code', '') # استلام الرمز السري

        # التحقق من الرمز السري
        conn = sqlite3.connect('attendance.db')
        c = conn.cursor()
        c.execute("SELECT pin_code FROM employees WHERE name=?", (employee_name,))
        emp_result = c.fetchone()
        conn.close()

        if emp_result and emp_result[0]: # إذا كان للموظف رمز سري
            if emp_result[0] != pin_input:
                return jsonify({"status": "error", "message": "الرمز السري غير صحيح!"})

        # التحقق من الوردية والتأخير (فقط عند تسجيل الدخول)
        shift_status = ""
        if record_type == 'Check-in':
            conn = sqlite3.connect('attendance.db')
            c = conn.cursor()
            c.execute("""
                SELECT s.start_time, s.grace_period 
                FROM employees e 
                JOIN shifts s ON e.shift_id = s.id 
                WHERE e.name = ?
            """, (employee_name,))
            shift_result = c.fetchone()
            conn.close()
            
            if shift_result:
                start_time_str, grace_period = shift_result
                now = datetime.now()
                
                # تحويل وقت البداية إلى datetime لليوم الحالي
                start_hour, start_minute = map(int, start_time_str.split(':'))
                shift_start = now.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)
                
                # حساب وقت السماح
                allowed_time = shift_start + timedelta(minutes=grace_period)
                
                if now > allowed_time:
                    minutes_late = int((now - shift_start).total_seconds() / 60)
                    shift_status = f" | Late ({minutes_late} min)"
                else:
                    shift_status = " | On Time"

        # تحميل الإعدادات من قاعدة البيانات
        settings = get_settings()
        face_check_enabled = settings['face_detection_enabled']

        # التحقق من الموقع الجغرافي
        status = "Out of Range"
        matched_location = None
        
        if lat and lon:
            conn = sqlite3.connect('attendance.db')
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            c.execute("SELECT * FROM locations")
            locations = c.fetchall()
            conn.close()

            if locations:
                min_dist = float('inf')
                for loc in locations:
                    dist = calculate_distance(lat, lon, loc['latitude'], loc['longitude'])
                    if dist < min_dist:
                        min_dist = dist
                    
                    if dist <= loc['radius']:
                        status = "Valid"
                        matched_location = loc['name']
                        break
                
                if status == "Out of Range":
                    status = f"Out of Range (Nearest: {int(min_dist)}m)"
            else:
                # استخدام الإعدادات الافتراضية إذا لم توجد مواقع
                office_lat = settings['office_lat']
                office_lon = settings['office_lon']
                allowed_radius = settings['allowed_radius']
                
                distance = calculate_distance(lat, lon, office_lat, office_lon)
                if distance <= allowed_radius:
                    status = "Valid"
                else:
                    status = f"Out of Range ({int(distance)}m)"
        else:
            status = "No Location"
            
        if matched_location:
            status += f" ({matched_location})"
            
        status += shift_status

        # 1. معالجة الصورة (تأتي بصيغة Base64)
        if image_data:
            # إزالة الترويسة data:image/png;base64,
            header, encoded = image_data.split(",", 1)
            image_binary = base64.b64decode(encoded)
            
            # التحقق من وجود وجه باستخدام OpenCV (فقط إذا كان مفعلاً)
            if face_check_enabled:
                try:
                    # تحويل الصورة إلى مصفوفة NumPy
                    nparr = np.frombuffer(image_binary, np.uint8)
                    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                    
                    # تحميل مصنف Haar Cascade للوجوه
                    face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
                    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                    faces = face_cascade.detectMultiScale(gray, 1.1, 4)
                    
                    if len(faces) == 0:
                        status += " | No Face Detected"
                    else:
                        status += f" | Face Detected ({len(faces)})"
                        
                        # --- بداية منطق المقارنة ---
                        # البحث عن صورة الموظف المخزنة
                        conn = sqlite3.connect('attendance.db')
                        c = conn.cursor()
                        c.execute("SELECT photo_path FROM employees WHERE name=? LIMIT 1", (employee_name,))
                        result = c.fetchone()
                        conn.close()
                        
                        if result and result[0]:
                            stored_photo_path = result[0]
                            # نستخدم أول وجه مكتشف للمقارنة
                            (x, y, w, h) = faces[0]
                            face_roi = img[y:y+h, x:x+w]
                            
                            # مقارنة الوجه المكتشف مع الصورة المخزنة
                            # ملاحظة: نقارن الوجه المكتشف (ROI) مع الصورة الأصلية (أو يمكن تحسينها بقص الوجه من الأصلية أيضاً)
                            # هنا سنرسل الصورة الكاملة للمقارنة للتبسيط حالياً، أو يمكن تحسين الدالة لتقبل ROI
                            # الأفضل: نقارن ROI الحالي مع صورة الموظف كاملة (بافتراض صورة الموظف هي وجه فقط)
                            similarity = compare_faces_histogram(stored_photo_path, face_roi)
                            
                            # عتبة التطابق (تجريبية)
                            match_threshold = 0.5 
                            if similarity > match_threshold:
                                status += f" | Match Confirmed ({int(similarity*100)}%)"
                            else:
                                status += f" | Low Match ({int(similarity*100)}%)"
                        else:
                            status += " | No Reference Photo"
                        # --- نهاية منطق المقارنة ---
                        
                except Exception as e:
                    print(f"Face detection error: {e}")
                    status += " | Face Check Error"
            
            # تكوين اسم ملف فريد
            filename = f"{employee_name}_{record_type}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            filepath = os.path.join(UPLOAD_FOLDER, filename)
            
            # حفظ الصورة
            with open(filepath, 'wb') as f:
                f.write(image_binary)
        else:
            filepath = None

        # 2. حفظ البيانات في قاعدة البيانات
        conn = sqlite3.connect('attendance.db')
        c = conn.cursor()
        c.execute("INSERT INTO logs (employee_name, timestamp, latitude, longitude, image_path, status, type) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (employee_name, datetime.now(), lat, lon, filepath, status, record_type))
        conn.commit()
        conn.close()

        message = f"تم {record_type} بنجاح!"
        if "Out of Range" in status:
            message += " (تنبيه: أنت بعيد عن موقع الشركة)"
        if "No Face Detected" in status:
            message += " (تنبيه: لم يتم التعرف على وجه واضح)"

        return jsonify({"status": "success", "message": message})

    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

if __name__ == '__main__':
    # تشغيل التطبيق على الشبكة المحلية ليمكن الوصول إليه من الجوال
    # ملاحظة: لكي تعمل الكاميرا والموقع الجغرافي من الجوال، يجب استخدام HTTPS في بيئة الإنتاج
    app.run(host='0.0.0.0', port=5001, debug=True, ssl_context='adhoc')