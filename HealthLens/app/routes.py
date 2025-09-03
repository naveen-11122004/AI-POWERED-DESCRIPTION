from app import app, mongo, mail, socketio
from flask import render_template, request, redirect, url_for, flash, session
from flask_mail import Message
from werkzeug.security import generate_password_hash, check_password_hash
import os
from PIL import Image
import pytesseract
from bson.objectid import ObjectId
import random
from datetime import datetime, timedelta, timezone
import re
from flask import jsonify
from flask_socketio import join_room, leave_room, emit

# Tesseract OCR configuration
try:
    # Try different common paths for Tesseract
    tesseract_paths = [
        r'C:\Program Files\Tesseract-OCR\tesseract.exe',
        r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
        os.environ.get('TESSERACT_PATH')
    ]
    
    for path in tesseract_paths:
        if path and os.path.exists(path):
            pytesseract.pytesseract.tesseract_cmd = path
            print(f"Found Tesseract at: {path}")
            break
    else:
        print("WARNING: Tesseract OCR path not found. OCR functionality will not work.")
except Exception as e:
    print(f"Error configuring Tesseract: {e}")

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        users = mongo.db.users
        existing_user = users.find_one({'email': request.form['email']})

        if existing_user is None:
            hashed_password = generate_password_hash(request.form['password'])
            # Role selection from form
            selected_role = request.form.get('role', 'user').lower()

            # Security rules:
            # 1. Allow 'user' always
            # 2. Allow 'doctor' and create doctor profile
            # 3. Allow 'admin' only if there is currently no admin user
            allowed_roles = ['user', 'doctor', 'admin']
            if selected_role not in allowed_roles:
                selected_role = 'user'

            if selected_role == 'admin':
                existing_admin = users.find_one({'role': 'admin'})
                if existing_admin:
                    flash('An admin already exists. Cannot create another admin via public registration.', 'danger')
                    return redirect(url_for('register'))

            user_doc = {
                'name': request.form['name'],
                'email': request.form['email'],
                'password': hashed_password,
                'role': selected_role,
                'registration_date': datetime.now()
            }
            user_id = users.insert_one(user_doc).inserted_id

            # If doctor, create doctor profile document
            if selected_role == 'doctor':
                specialty = request.form.get('specialty', 'General Practitioner')
                mongo.db.doctors.insert_one({
                    'name': request.form['name'],
                    'email': request.form['email'],
                    'specialty': specialty,
                    'available': True,
                    'user_id': str(user_id)
                })

            if selected_role == 'admin':
                flash('Admin account created successfully!', 'success')
            elif selected_role == 'doctor':
                flash('Doctor account created successfully!', 'success')
            else:
                flash('User registered successfully!', 'success')

            return redirect(url_for('login'))
        
        flash('User already exists!', 'danger')
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        users = mongo.db.users
        login_user = users.find_one({'email': request.form['email']})

        if login_user and check_password_hash(login_user['password'], request.form['password']):
            # Generate OTP
            otp = random.randint(100000, 999999)
            session['otp'] = otp
            session['otp_email'] = login_user['email']
            session['otp_generated_at'] = datetime.now(timezone.utc)

            # Send OTP email
            msg = Message("Your HealthLens Login OTP", recipients=[login_user['email']])
            msg.body = f"Your One-Time Password is: {otp}\nThis OTP is valid for 10 minutes."
            mail.send(msg)
            
            flash('An OTP has been sent to your email.', 'success')
            return redirect(url_for('verify_otp'))

        flash('Invalid email or password', 'danger')
    return render_template('login.html')

@app.route('/verify_otp', methods=['GET', 'POST'])
def verify_otp():
    if 'otp_email' not in session:
        return redirect(url_for('login'))

    if request.method == 'POST':
        user_otp = request.form['otp']
        
        # Check if OTP has expired (e.g., 10 minutes validity)
        generated_time = session.get('otp_generated_at', datetime.min.replace(tzinfo=timezone.utc))
        if datetime.now(timezone.utc) - generated_time > timedelta(minutes=10):
            flash('OTP has expired. Please log in again to get a new one.', 'danger')
            session.pop('otp', None)
            session.pop('otp_email', None)
            session.pop('otp_generated_at', None)
            return redirect(url_for('login'))

        if str(session.get('otp')) == user_otp:
            users = mongo.db.users
            user_data = users.find_one({'email': session['otp_email']})
            
            session.pop('otp', None)
            session.pop('otp_email', None)
            session.pop('otp_generated_at', None)

            session['email'] = user_data['email']
            session['role'] = user_data.get('role', 'user')
            flash('Login successful!', 'success')

            if session['role'] == 'admin':
                return redirect(url_for('admin_dashboard'))
            elif session['role'] == 'doctor':
                return redirect(url_for('doctor_dashboard'))
            else:
                return redirect(url_for('user_dashboard'))
        else:
            flash('Invalid OTP. Please try again.', 'danger')
    
    return render_template('verify_otp.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('login'))

@app.route('/user_dashboard')
def user_dashboard():
    if 'email' not in session or session.get('role') != 'user':
        return redirect(url_for('login'))
    
    # Get user's medicines
    medicines_collection = mongo.db.medicines
    user_medicines = list(medicines_collection.find({'user_email': session['email']}))
    
    # Get user's settings
    settings_collection = mongo.db.user_settings
    user_settings = settings_collection.find_one({'email': session['email']})
    if not user_settings:
        # Create default settings if none exist
        user_settings = {
            'email': session['email'],
            'breakfast_time': '08:00',
            'lunch_time': '13:00',
            'dinner_time': '20:00'
        }
        settings_collection.insert_one(user_settings)
    
    # Get upcoming appointments
    appointments_collection = mongo.db.appointments
    appointments = list(appointments_collection.find({
        'patient_email': session['email'],
        'status': {'$in': ['pending', 'confirmed']}
    }))
    
    doctors_collection = mongo.db.doctors
    # Add sample doctors for demonstration if the collection is empty
    if doctors_collection.count_documents({}) == 0:
        sample_doctors = [
            {'name': 'Dr. Emily Carter', 'specialty': 'Cardiologist', 'email': 'emily.carter@example.com', 'available': True},
            {'name': 'Dr. Benjamin Lee', 'specialty': 'Neurologist', 'email': 'benjamin.lee@example.com', 'available': False},
            {'name': 'Dr. Olivia Rodriguez', 'specialty': 'Pediatrician', 'email': 'olivia.rodriguez@example.com', 'available': True}
        ]
        doctors_collection.insert_many(sample_doctors)

    available_doctors = list(doctors_collection.find({'available': True}))
    for d in available_doctors:
        try:
            d['id'] = str(d.get('_id'))
        except Exception:
            d['id'] = ''
    return render_template('user_dashboard.html', 
                           doctors=available_doctors, 
                           medicines=user_medicines,
                           user_settings=user_settings,
                           appointments=appointments)

@app.route('/admin_dashboard')
def admin_dashboard():
    if 'email' not in session or session.get('role') != 'admin':
        return redirect(url_for('login'))
    
    # Get all users
    users = list(mongo.db.users.find())
    
    # Get all doctors
    doctors = list(mongo.db.doctors.find())
    
    # Get all appointments
    appointments = list(mongo.db.appointments.find())
    
    # Calculate statistics
    stats = {
        'total_users': mongo.db.users.count_documents({'role': 'user'}),
        'total_doctors': mongo.db.doctors.count_documents({}),
        'total_prescriptions': mongo.db.prescriptions.count_documents({}),
        'active_appointments': mongo.db.appointments.count_documents({'status': {'$in': ['pending', 'confirmed']}})
    }
    
    # Get system settings
    settings_collection = mongo.db.system_settings
    settings = settings_collection.find_one({})
    if not settings:
        # Create default settings if none exist
        settings = {
            'email_notifications': True,
            'doctor_approval': True,
            'appointment_confirmation': True,
            'maintenance_mode': False
        }
        settings_collection.insert_one(settings)
    
    return render_template('admin_dashboard.html', 
                           users=users, 
                           doctors=doctors,
                           appointments=appointments,
                           stats=stats,
                           settings=settings)

@app.route('/doctor_dashboard')
def doctor_dashboard():
    if 'email' not in session or session.get('role') != 'doctor':
        return redirect(url_for('login'))
    
    # Get doctor's information
    doctor = mongo.db.doctors.find_one({'email': session['email']})
    
    if not doctor:
        flash('Doctor profile not found.', 'danger')
        return redirect(url_for('logout'))
    
    # Get doctor's appointments
    appointments_collection = mongo.db.appointments
    appointments = list(appointments_collection.find({'doctor_id': str(doctor.get('_id'))}))
    
    # Get doctor's recent patients
    patients = set()
    for appointment in appointments:
        patients.add(appointment.get('patient_email'))
    
    # Get user details for each patient
    recent_patients = []
    for patient_email in patients:
        patient = mongo.db.users.find_one({'email': patient_email})
        if patient:
            # Find most recent appointment for this patient
            last_appointment = appointments_collection.find_one(
                {'patient_email': patient_email, 'doctor_id': str(doctor.get('_id'))},
                sort=[('date', -1)]
            )
            last_visit = last_appointment.get('date', 'N/A') if last_appointment else 'N/A'
            
            recent_patients.append({
                'id': str(patient.get('_id')),
                'name': patient.get('name', patient_email),
                'email': patient_email,
                'last_visit': last_visit
            })
    
    # Get doctor's availability
    days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    time_slots = ['09:00', '10:00', '11:00', '12:00', '14:00', '15:00', '16:00', '17:00']
    
    # Get doctor's schedule from database
    schedules = list(mongo.db.schedules.find({'doctor_id': str(doctor.get('_id'))}))
    
    # Convert to a format easier to work with in the template
    availability = {}
    for day in days:
        availability[day] = {}
        for time in time_slots:
            availability[day][time] = False
            
    for schedule in schedules:
        day = schedule.get('day')
        for slot in schedule.get('slots', []):
            time = slot.get('time')
            available = slot.get('available', False)
            if day in availability and time in availability[day]:
                availability[day][time] = available
    
    return render_template('doctor_dashboard.html',
                          doctor=doctor,
                          appointments=appointments,
                          recent_patients=recent_patients,
                          days=days,
                          time_slots=time_slots,
                          availability=availability)

# --------------------- Medicine Management ---------------------
@app.route('/update_meal_times', methods=['POST'])
def update_meal_times():
    if 'email' not in session:
        return redirect(url_for('login'))
    
    breakfast_time = request.form.get('breakfast_time', '08:00')
    lunch_time = request.form.get('lunch_time', '13:00')
    dinner_time = request.form.get('dinner_time', '20:00')
    
    # Update or insert settings
    settings_collection = mongo.db.user_settings
    settings_collection.update_one(
        {'email': session['email']},
        {'$set': {
            'breakfast_time': breakfast_time,
            'lunch_time': lunch_time,
            'dinner_time': dinner_time
        }},
        upsert=True
    )
    
    flash('Meal times updated successfully!', 'success')
    return redirect(url_for('user_dashboard'))

# --------------------- Appointment Management ---------------------
@app.route('/book_appointment/<doctor_id>', methods=['GET', 'POST'])
def book_appointment(doctor_id):
    if 'email' not in session:
        return redirect(url_for('login'))
    
    doctor = mongo.db.doctors.find_one({'_id': ObjectId(doctor_id)})
    if not doctor:
        flash('Doctor not found', 'danger')
        return redirect(url_for('user_dashboard'))
    
    if request.method == 'POST':
        date = request.form.get('date')
        time = request.form.get('time')
        
        if not date or not time:
            flash('Please select a date and time', 'danger')
            return redirect(url_for('book_appointment', doctor_id=doctor_id))
        
        # Check if the slot is available
        is_available = check_appointment_availability(doctor_id, date, time)
        if not is_available:
            flash('This time slot is no longer available. Please select another.', 'danger')
            return redirect(url_for('book_appointment', doctor_id=doctor_id))
        
        # Create the appointment
        appointments_collection = mongo.db.appointments
        appointments_collection.insert_one({
            'doctor_id': doctor_id,
            'doctor_name': doctor.get('name', 'Unknown Doctor'),
            'patient_email': session['email'],
            'patient_name': session.get('name', session['email']),
            'date': date,
            'time': time,
            'status': 'pending',
            'created_at': datetime.now()
        })
        
        # Send email notification to doctor
        msg = Message("New Appointment Request",
                      recipients=[doctor.get('email')])
        msg.html = f"""
        <h2>New Appointment Request</h2>
        <p>A new appointment has been requested by {session.get('name', session['email'])}.</p>
        <p><strong>Date:</strong> {date}</p>
        <p><strong>Time:</strong> {time}</p>
        <p>Please log in to your dashboard to confirm or reschedule this appointment.</p>
        """
        mail.send(msg)
        
        flash('Appointment requested successfully! You will be notified when the doctor confirms.', 'success')
        return redirect(url_for('user_dashboard'))
    
    # Get available slots for this doctor
    available_slots = get_doctor_available_slots(doctor_id)
    
    return render_template('book_appointment.html', doctor=doctor, available_slots=available_slots)

def check_appointment_availability(doctor_id, date, time):
    # Check if an appointment already exists for this doctor at this time
    existing = mongo.db.appointments.find_one({
        'doctor_id': doctor_id,
        'date': date,
        'time': time,
        'status': {'$ne': 'cancelled'}  # Exclude cancelled appointments
    })
    
    if existing:
        return False
    
    # Check if the doctor is available at this time (based on schedules)
    # Convert date string to day of week
    try:
        dt = datetime.strptime(date, '%Y-%m-%d')
        day_of_week = dt.strftime('%a')  # e.g., 'Mon', 'Tue', etc.
        
        schedule = mongo.db.schedules.find_one({
            'doctor_id': doctor_id,
            'day': day_of_week
        })
        
        if not schedule:
            return False
        
        # Find the matching time slot
        for slot in schedule.get('slots', []):
            if slot.get('time') == time and slot.get('available', False):
                return True
        
        return False
    except Exception:
        # If any error occurs, assume the slot is not available
        return False

def get_doctor_available_slots(doctor_id):
    # Get all schedules for this doctor
    schedules = list(mongo.db.schedules.find({'doctor_id': doctor_id}))
    
    # Get booked appointments to exclude those slots
    booked_appointments = list(mongo.db.appointments.find({
        'doctor_id': doctor_id,
        'status': {'$ne': 'cancelled'}
    }))
    
    # Create a dict of booked slots for quick lookup
    booked_slots = {}
    for appointment in booked_appointments:
        date = appointment.get('date')
        time = appointment.get('time')
        if date not in booked_slots:
            booked_slots[date] = []
        booked_slots[date].append(time)
    
    # Generate available slots for the next 30 days
    available_slots = {}
    today = datetime.now()
    
    for i in range(30):  # Next 30 days
        date = (today + timedelta(days=i)).strftime('%Y-%m-%d')
        day_of_week = (today + timedelta(days=i)).strftime('%a')  # e.g., 'Mon', 'Tue', etc.
        
        # Find schedule for this day of week
        day_schedule = None
        for schedule in schedules:
            if schedule.get('day') == day_of_week:
                day_schedule = schedule
                break
        
        if day_schedule:
            # Get available slots for this day
            available_slots[date] = []
            for slot in day_schedule.get('slots', []):
                time = slot.get('time')
                available = slot.get('available', False)
                
                # Check if the slot is not booked and is available
                if available and (date not in booked_slots or time not in booked_slots[date]):
                    available_slots[date].append(time)
    
    return available_slots

@app.route('/update_doctor_availability', methods=['POST'])
def update_doctor_availability():
    if 'email' not in session or session.get('role') != 'doctor':
        return redirect(url_for('login'))
    
    doctor = mongo.db.doctors.find_one({'email': session['email']})
    if not doctor:
        flash('Doctor profile not found.', 'danger')
        return redirect(url_for('logout'))
    
    doctor_id = str(doctor.get('_id'))
    
    # Parse availability data from form
    availability = request.form.getlist('availability')
    days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    time_slots = ['09:00', '10:00', '11:00', '12:00', '14:00', '15:00', '16:00', '17:00']
    
    # Create schedules for each day
    for day in days:
        slots = []
        for time in time_slots:
            # Check if this day-time combination is in the availability data
            field_name = f"availability[{day}][{time}]"
            available = field_name in availability
            
            slots.append({
                'time': time,
                'available': available
            })
        
        # Update or insert schedule for this day
        mongo.db.schedules.update_one(
            {'doctor_id': doctor_id, 'day': day},
            {'$set': {
                'doctor_id': doctor_id,
                'doctor_name': doctor.get('name', 'Unknown Doctor'),
                'day': day,
                'slots': slots
            }},
            upsert=True
        )
    
    flash('Availability updated successfully!', 'success')
    return redirect(url_for('doctor_dashboard'))

@app.route('/update_appointment_status/<appointment_id>/<status>')
def update_appointment_status(appointment_id, status):
    if 'email' not in session or session.get('role') not in ['doctor', 'admin']:
        return redirect(url_for('login'))
    
    valid_statuses = ['pending', 'confirmed', 'completed', 'cancelled']
    if status not in valid_statuses:
        flash('Invalid status', 'danger')
        return redirect(url_for('doctor_dashboard' if session.get('role') == 'doctor' else 'admin_dashboard'))
    
    # Update appointment status
    appointments_collection = mongo.db.appointments
    appointment = appointments_collection.find_one({'_id': ObjectId(appointment_id)})
    
    if not appointment:
        flash('Appointment not found', 'danger')
        return redirect(url_for('doctor_dashboard' if session.get('role') == 'doctor' else 'admin_dashboard'))
    
    # Update the appointment
    appointments_collection.update_one(
        {'_id': ObjectId(appointment_id)},
        {'$set': {'status': status}}
    )
    
    # Send email notification to patient
    patient_email = appointment.get('patient_email')
    doctor_name = appointment.get('doctor_name', 'your doctor')
    appointment_date = appointment.get('date', 'the scheduled date')
    appointment_time = appointment.get('time', 'the scheduled time')
    
    msg = Message(f"Appointment {status.capitalize()}",
                  recipients=[patient_email])
    
    if status == 'confirmed':
        msg.html = f"""
        <h2>Appointment Confirmed</h2>
        <p>Your appointment with {doctor_name} has been confirmed for {appointment_date} at {appointment_time}.</p>
        <p>Please arrive 10 minutes before your scheduled time.</p>
        <p>If you need to cancel or reschedule, please do so at least 24 hours in advance.</p>
        """
    elif status == 'cancelled':
        msg.html = f"""
        <h2>Appointment Cancelled</h2>
        <p>Your appointment with {doctor_name} for {appointment_date} at {appointment_time} has been cancelled.</p>
        <p>Please log in to your dashboard to schedule a new appointment.</p>
        """
    
    mail.send(msg)
    
    flash(f'Appointment {status.capitalize()}', 'success')
    return redirect(url_for('doctor_dashboard' if session.get('role') == 'doctor' else 'admin_dashboard'))

# --------------------- Patient and Doctor View Routes ---------------------
@app.route('/view_patient/<patient_id>')
def view_patient(patient_id):
    if 'email' not in session or session.get('role') != 'doctor':
        return redirect(url_for('login'))
    
    patient = mongo.db.users.find_one({'_id': ObjectId(patient_id)})
    if not patient:
        flash('Patient not found', 'danger')
        return redirect(url_for('doctor_dashboard'))
    
    # Get patient's prescriptions
    prescriptions = list(mongo.db.prescriptions.find({'user_email': patient.get('email')}))
    
    # Get patient's appointments with this doctor
    doctor = mongo.db.doctors.find_one({'email': session['email']})
    appointments = []
    if doctor:
        appointments = list(mongo.db.appointments.find({
            'doctor_id': str(doctor.get('_id')),
            'patient_email': patient.get('email')
        }))
    
    return render_template('view_patient.html', patient=patient, prescriptions=prescriptions, appointments=appointments)

@app.route('/chat_with_patient/<patient_id>')
def chat_with_patient(patient_id):
    if 'email' not in session or session.get('role') != 'doctor':
        return redirect(url_for('login'))
    
    patient = mongo.db.users.find_one({'_id': ObjectId(patient_id)})
    if not patient:
        flash('Patient not found', 'danger')
        return redirect(url_for('doctor_dashboard'))
    
    # Create a room ID based on doctor email and patient email
    doctor = mongo.db.doctors.find_one({'email': session['email']})
    if not doctor:
        flash('Doctor profile not found', 'danger')
        return redirect(url_for('doctor_dashboard'))
    
    room = f"chat_{doctor.get('_id')}_{patient_id}"
    
    return render_template('chat_room.html', 
                          room=room, 
                          peer_name=patient.get('name', patient.get('email')),
                          self_name=doctor.get('name', session['email']))

# --------------------- Admin Management Routes ---------------------
@app.route('/admin/manage_schedule/<doctor_id>')
def admin_manage_schedule(doctor_id):
    if 'email' not in session or session.get('role') != 'admin':
        return redirect(url_for('login'))
    
    doctor = mongo.db.doctors.find_one({'_id': ObjectId(doctor_id)})
    if not doctor:
        flash('Doctor not found', 'danger')
        return redirect(url_for('admin_dashboard'))
    
    # Get doctor's schedules
    schedules = list(mongo.db.schedules.find({'doctor_id': doctor_id}))
    
    # Prepare data for template
    days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
    time_slots = ['09:00', '10:00', '11:00', '12:00', '14:00', '15:00', '16:00', '17:00']
    
    # Convert to a format easier to work with in the template
    availability = {}
    for day in days:
        availability[day] = {}
        for time in time_slots:
            availability[day][time] = False
            
    for schedule in schedules:
        day = schedule.get('day')
        for slot in schedule.get('slots', []):
            time = slot.get('time')
            available = slot.get('available', False)
            if day in availability and time in availability[day]:
                availability[day][time] = available
    
    return render_template('admin_manage_schedule.html', 
                           doctor=doctor, 
                           days=days,
                           time_slots=time_slots,
                           availability=availability)

@app.route('/admin/add_user', methods=['POST'])
def admin_add_user():
    if 'email' not in session or session.get('role') != 'admin':
        return redirect(url_for('login'))
    
    name = request.form.get('name')
    email = request.form.get('email')
    password = request.form.get('password')
    role = request.form.get('role')
    
    if not name or not email or not password or not role:
        flash('All fields are required', 'danger')
        return redirect(url_for('admin_dashboard'))
    
    # Check if user already exists
    existing_user = mongo.db.users.find_one({'email': email})
    if existing_user:
        flash('User with this email already exists', 'danger')
        return redirect(url_for('admin_dashboard'))
    
    # Create new user
    hashed_password = generate_password_hash(password)
    mongo.db.users.insert_one({
        'name': name,
        'email': email,
        'password': hashed_password,
        'role': role,
        'registration_date': datetime.now()
    })
    
    # If role is doctor, also add to doctors collection
    if role == 'doctor':
        mongo.db.doctors.insert_one({
            'name': name,
            'email': email,
            'specialty': request.form.get('specialty', 'General Practitioner'),
            'available': True
        })
    
    flash('User added successfully!', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/add_doctor', methods=['POST'])
def admin_add_doctor():
    if 'email' not in session or session.get('role') != 'admin':
        return redirect(url_for('login'))
    
    name = request.form.get('name')
    email = request.form.get('email')
    password = request.form.get('password')
    specialty = request.form.get('specialty')
    available = request.form.get('available') == 'true'
    
    if not name or not email or not password or not specialty:
        flash('All fields are required', 'danger')
        return redirect(url_for('admin_dashboard'))
    
    # Check if doctor already exists
    existing_doctor = mongo.db.doctors.find_one({'email': email})
    if existing_doctor:
        flash('Doctor with this email already exists', 'danger')
        return redirect(url_for('admin_dashboard'))
    
    # Create new user with doctor role
    hashed_password = generate_password_hash(password)
    user_id = mongo.db.users.insert_one({
        'name': name,
        'email': email,
        'password': hashed_password,
        'role': 'doctor',
        'registration_date': datetime.now()
    }).inserted_id
    
    # Create doctor profile
    doctor_id = mongo.db.doctors.insert_one({
        'name': name,
        'email': email,
        'specialty': specialty,
        'available': available,
        'user_id': str(user_id)
    }).inserted_id
    
    # Create default schedule for the new doctor
    days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri']
    time_slots = ['09:00', '10:00', '11:00', '12:00', '14:00', '15:00', '16:00', '17:00']
    
    for day in days:
        slots = []
        for time in time_slots:
            slots.append({
                'time': time,
                'available': True  # Default to available
            })
        
        mongo.db.schedules.insert_one({
            'doctor_id': str(doctor_id),
            'doctor_name': name,
            'day': day,
            'slots': slots
        })
    
    flash('Doctor added successfully with default schedule!', 'success')
    return redirect(url_for('admin_dashboard'))

# --------------------- Chat Pages ---------------------
@app.route('/chat')
def chat_lobby():
    if 'email' not in session:
        return redirect(url_for('login'))
    role = session.get('role')
    doctors = list(mongo.db.doctors.find({'available': True}))
    for d in doctors:
        try:
            d['id'] = str(d.get('_id'))
        except Exception:
            d['id'] = ''
    return render_template('chat_lobby.html', role=role, doctors=doctors)

@app.route('/chat/<doctor_id>')
def chat_with_doctor(doctor_id):
    if 'email' not in session or session.get('role') != 'user':
        return redirect(url_for('login'))
    doctor = mongo.db.doctors.find_one({'_id': ObjectId(doctor_id)})
    if not doctor:
        flash('Doctor not found', 'danger')
        return redirect(url_for('chat_lobby'))
    room = f"room_{doctor_id}"
    return render_template('chat_room.html', room=room, peer_name=doctor.get('name'), self_name=session['email'])

@app.route('/chat/doctor')
def chat_doctor_room():
    if 'email' not in session or session.get('role') != 'doctor':
        return redirect(url_for('login'))
    # Doctor can join own persistent room keyed by their user id/email
    doc = mongo.db.doctors.find_one({'email': session['email']})
    if not doc:
        flash('Doctor profile not found.', 'danger')
        return redirect(url_for('doctor_dashboard'))
    room = f"room_{doc.get('_id')}"
    return render_template('chat_room.html', room=room, peer_name='Patients', self_name=session['email'])

# --------------------- Admin Availability Management ---------------------
@app.route('/admin_availability')
def admin_availability():
    if 'email' not in session or session.get('role') != 'admin':
        return redirect(url_for('login'))
    return render_template('admin_availability.html')

@app.route('/seed_week_availability', methods=['POST'])
def seed_week_availability():
    if 'email' not in session or session.get('role') != 'admin':
        return redirect(url_for('login'))
    
    # Get all doctors
    doctors = list(mongo.db.doctors.find())
    
    # Sample time slots
    time_slots = ['09:00', '10:00', '11:00', '12:00', '14:00', '15:00', '16:00', '17:00']
    days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri']
    
    # Delete existing schedules
    mongo.db.schedules.delete_many({})
    
    # Create schedules for each doctor
    for doctor in doctors:
        doctor_id = str(doctor.get('_id'))
        doctor_name = doctor.get('name', 'Unknown Doctor')
        
        for day in days:
            slots = []
            for time in time_slots:
                # Randomly set availability (80% chance of being available)
                available = random.random() < 0.8
                
                slots.append({
                    'time': time,
                    'available': available
                })
            
            # Create schedule for this day
            mongo.db.schedules.insert_one({
                'doctor_id': doctor_id,
                'doctor_name': doctor_name,
                'day': day,
                'slots': slots
            })
    
    flash('Weekly schedules have been created for all doctors!', 'success')
    return redirect(url_for('admin_availability'))

@app.route('/api/availability')
def api_availability():
    if 'email' not in session or session.get('role') != 'admin':
        return jsonify({'error': 'Unauthorized'}), 401
    
    day_filter = request.args.get('day')
    query = {}
    if day_filter:
        query['day'] = day_filter
    
    schedules = list(mongo.db.schedules.find(query))
    # Convert ObjectId to string for JSON serialization
    for schedule in schedules:
        if '_id' in schedule:
            schedule['_id'] = str(schedule['_id'])
    
    return jsonify(schedules)

# --------------------- Message Center ---------------------
@app.route('/message_center')
def message_center():
    if 'email' not in session or session.get('role') not in ['doctor', 'admin']:
        return redirect(url_for('login'))
        
    messages_collection = mongo.db.messages
    user_email = session['email']
    
    # Get all messages where the user is either sender or receiver
    messages = list(messages_collection.find({
        '$or': [
            {'sender_email': user_email},
            {'receiver_email': user_email}
        ]
    }).sort('timestamp', -1))
    
    # Get unique users involved in conversations
    contacts = set()
    for msg in messages:
        contacts.add(msg['sender_email'])
        contacts.add(msg['receiver_email'])
    contacts.discard(user_email)  # Remove self from contacts
    
    # Get user details for contacts
    users = mongo.db.users
    contact_details = []
    for email in contacts:
        user = users.find_one({'email': email})
        if user:
            contact_details.append({
                'email': email,
                'name': user.get('name', email),
                'role': user.get('role', 'user')
            })
    
    return render_template('message_center.html', 
                         messages=messages,
                         contacts=contact_details)

# --------------------- Socket.IO Events ---------------------
@socketio.on('join')
def on_join(data):
    room = data.get('room')
    user = data.get('user')
    if room:
        join_room(room)
        emit('system', {'msg': f"{user} joined."}, room=room)

@socketio.on('leave')
def on_leave(data):
    room = data.get('room')
    user = data.get('user')
    if room:
        leave_room(room)
        emit('system', {'msg': f"{user} left."}, room=room)

@socketio.on('message')
def on_message(data):
    room = data.get('room')
    msg = data.get('msg')
    user = data.get('user')
    if room and msg:
        emit('message', {'user': user, 'msg': msg, 'ts': datetime.now().isoformat()}, room=room)

@app.route('/upload_prescription', methods=['POST'])
def upload_prescription():
    if 'email' not in session:
        return redirect(url_for('login'))

    if 'prescription' not in request.files:
        flash('No file part', 'danger')
        return redirect(url_for('user_dashboard'))

    file = request.files['prescription']
    if file.filename == '':
        flash('No selected file', 'danger')
        return redirect(url_for('user_dashboard'))

    if file:
        filename = file.filename
        upload_folder = os.path.join(app.root_path, '..', 'uploads')
        os.makedirs(upload_folder, exist_ok=True) # Ensure the directory exists
        filepath = os.path.join(upload_folder, filename)
        file.save(filepath)

        # --- Prescription Portfolio Generation ---
        try:
            # 1. OCR Processing
            raw_text = pytesseract.image_to_string(Image.open(filepath))

            # 2. Extract medicines, dates, and times using more sophisticated regex patterns
            # Dates pattern (covers formats like MM/DD/YYYY, DD-MM-YYYY, etc.)
            dates = re.findall(r'\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b', raw_text)
            next_appointment_date = dates[-1] if dates else None
            
            # Medicine patterns (simplified for demonstration)
            medicine_pattern = r'([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s+(\d+(?:\.\d+)?)\s*(mg|ml|mcg)?\s*(?:(\d+)\s*times?)?\s*(?:per|a)?\s*(?:day|daily)?'
            medicines = re.findall(medicine_pattern, raw_text)
            
            # Time patterns (morning, afternoon, evening, before/after food)
            time_pattern = r'(morning|afternoon|evening|night|before\s+food|after\s+food|empty\s+stomach)'
            times = re.findall(time_pattern, raw_text.lower())
            
            # Create structured data for medicines
            processed_medicines = []
            
            for i, med in enumerate(medicines):
                med_name, dosage, unit, frequency = med
                med_info = {
                    'name': med_name.strip(),
                    'dosage': dosage + ' ' + (unit if unit else ''),
                    'frequency': frequency if frequency else '1',
                    'morning': 'morning' in times,
                    'afternoon': 'afternoon' in times,
                    'evening': 'evening' in times or 'night' in times,
                    'before_food': 'before food' in times or 'empty stomach' in times,
                    'after_food': 'after food' in times,
                    'warnings': '',
                    'rest_required': 'rest' in raw_text.lower() or 'avoid driving' in raw_text.lower(),
                    'user_email': session['email']
                }
                
                # Check for warnings or precautions
                warnings = []
                if med_info['rest_required']:
                    warnings.append("Rest required after taking this medicine. Avoid driving.")
                if float(dosage) > 100 and unit and unit.lower() == 'mg':
                    warnings.append("High dosage detected. Please confirm with your doctor.")
                
                med_info['warnings'] = ", ".join(warnings)
                processed_medicines.append(med_info)
            
            # If medicines were successfully extracted, save them to database
            if processed_medicines:
                medicines_collection = mongo.db.medicines
                # Remove existing medicines for this user before adding new ones
                medicines_collection.delete_many({'user_email': session['email']})
                medicines_collection.insert_many(processed_medicines)
            
            # If next appointment date was found, save it
            if next_appointment_date:
                appointments_collection = mongo.db.user_appointments
                appointments_collection.insert_one({
                    'user_email': session['email'],
                    'next_appointment_date': next_appointment_date,
                    'reminder_sent': False
                })

            # 3. Create a professional portfolio
            portfolio_html = """
            <html>
            <head>
                <style>
                    body { font-family: Arial, sans-serif; max-width: 800px; margin: 0 auto; padding: 20px; }
                    h1 { color: #3498db; border-bottom: 2px solid #3498db; padding-bottom: 10px; }
                    h2 { color: #2c3e50; margin-top: 30px; }
                    .prescription-info { background-color: #f8f9fa; padding: 15px; border-radius: 5px; margin: 20px 0; }
                    .medicine-table { width: 100%; border-collapse: collapse; margin: 20px 0; }
                    .medicine-table th, .medicine-table td { padding: 12px; text-align: left; border-bottom: 1px solid #ddd; }
                    .medicine-table th { background-color: #3498db; color: white; }
                    .warning { color: #e74c3c; font-weight: bold; }
                    .appointment { background-color: #e8f4f8; padding: 15px; border-radius: 5px; margin: 20px 0; }
                    .timing-info { margin-top: 20px; padding: 15px; background-color: #f0f7fa; border-radius: 5px; }
                </style>
            </head>
            <body>
                <h1>HealthLens - Your Prescription Portfolio</h1>
                
                <div class="prescription-info">
                    <h2>Prescription Information</h2>
                    <p><strong>Date of Analysis:</strong> {analysis_date}</p>
                </div>
                
                <h2>Identified Medicines</h2>
            """.format(analysis_date=datetime.now().strftime('%Y-%m-%d'))
            
            if processed_medicines:
                portfolio_html += """
                <table class="medicine-table">
                    <thead>
                        <tr>
                            <th>Medicine</th>
                            <th>Dosage</th>
                            <th>Frequency</th>
                            <th>Timing</th>
                            <th>Special Instructions</th>
                        </tr>
                    </thead>
                    <tbody>
                """
                
                for med in processed_medicines:
                    timing = []
                    if med['morning']: timing.append("Morning")
                    if med['afternoon']: timing.append("Afternoon")
                    if med['evening']: timing.append("Evening")
                    
                    food_instructions = []
                    if med['before_food']: food_instructions.append("Before food")
                    if med['after_food']: food_instructions.append("After food")
                    
                    special_instructions = ", ".join(food_instructions)
                    
                    portfolio_html += """
                    <tr>
                        <td>{name}</td>
                        <td>{dosage}</td>
                        <td>{frequency} time(s) per day</td>
                        <td>{timing}</td>
                        <td>{instructions}</td>
                    </tr>
                    """.format(
                        name=med['name'],
                        dosage=med['dosage'],
                        frequency=med['frequency'],
                        timing=", ".join(timing) if timing else "As directed",
                        instructions=special_instructions
                    )
                
                portfolio_html += """
                    </tbody>
                </table>
                """
                
                # Add warnings section if any
                warnings_exist = any(med['warnings'] for med in processed_medicines)
                if warnings_exist:
                    portfolio_html += """
                    <h2>Important Warnings</h2>
                    <ul>
                    """
                    
                    for med in processed_medicines:
                        if med['warnings']:
                            portfolio_html += f"""
                            <li class="warning"><strong>{med['name']}:</strong> {med['warnings']}</li>
                            """
                    
                    portfolio_html += """
                    </ul>
                    """
            else:
                portfolio_html += "<p>No medicines were automatically detected in the prescription.</p>"
            
            # Add next appointment info if found
            if next_appointment_date:
                portfolio_html += f"""
                <div class="appointment">
                    <h2>Next Appointment</h2>
                    <p>Your next appointment is scheduled for <strong>{next_appointment_date}</strong>.</p>
                    <p>You will receive a reminder 2 days before the appointment.</p>
                </div>
                """
            
            # Add timing instructions
            portfolio_html += """
            <div class="timing-info">
                <h2>Medication Timing Recommendations</h2>
                <p>For optimal effectiveness, it's important to take your medicines at consistent times:</p>
                <ul>
                    <li><strong>Morning medications:</strong> Take with breakfast or 30 minutes before breakfast if specified as "before food".</li>
                    <li><strong>Afternoon medications:</strong> Take with lunch or 30 minutes before lunch if specified as "before food".</li>
                    <li><strong>Evening medications:</strong> Take with dinner or 30 minutes before dinner if specified as "before food".</li>
                </ul>
                <p>You can set your meal times in the Medicine Management section of your dashboard to receive timely reminders.</p>
            </div>
            
            <div>
                <h2>Original Prescription Text</h2>
                <pre style="white-space: pre-wrap; background-color: #f8f9fa; padding: 15px; border-radius: 5px;">{text}</pre>
            </div>
            </body>
            </html>
            """.format(text=raw_text)

            # 3. Store in DB
            prescriptions = mongo.db.prescriptions
            prescriptions.insert_one({
                'user_email': session['email'],
                'filename': filename,
                'text': raw_text,
                'portfolio_html': portfolio_html,
                'processed_medicines': processed_medicines,
                'next_appointment_date': next_appointment_date,
                'created_at': datetime.now()
            })

            # 4. Send email with portfolio and attachment
            msg = Message("Your HealthLens Prescription Portfolio",
                          recipients=[session['email']])
            msg.html = portfolio_html
            with app.open_resource(filepath) as fp:
                msg.attach(filename, file.content_type, fp.read())
            mail.send(msg)

            flash('Prescription processed! A comprehensive health portfolio has been sent to your email.', 'success')
        except Exception as e:
            flash(f'Error processing prescription: {e}', 'danger')

        return redirect(url_for('user_dashboard'))
