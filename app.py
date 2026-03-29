from sklearn.cluster import KMeans
from sklearn.linear_model import LinearRegression
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, session, flash, jsonify
import sqlite3
import json
import re
import time
from collections import Counter, defaultdict

app = Flask(__name__)
app.secret_key = "secret123"
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

# ================= SAFE CONVERSION FUNCTIONS =================

def safe_float(value, default=0):
    """Safely convert any value to float"""
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default

def safe_int(value, default=0):
    """Safely convert any value to int"""
    try:
        if value is None:
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default

# ================= DATABASE FUNCTIONS =================

def get_db():
    """Get database connection with timeout and WAL support"""
    conn = sqlite3.connect("database.db", timeout=20)
    conn.row_factory = sqlite3.Row
    
    # Enable WAL mode for better concurrency
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
    except:
        pass
    
    return conn

def init_db():
    """Initialize database with required tables"""
    db = get_db()
    cursor = db.cursor()
    
    # Create users table
    cursor.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        income INTEGER DEFAULT 0,
        goal INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # Create transactions table with all columns
    cursor.execute('''CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        amount INTEGER NOT NULL,
        transaction_type TEXT DEFAULT 'expense',
        category TEXT NOT NULL,
        note TEXT,
        date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_recurring BOOLEAN DEFAULT 0,
        frequency TEXT DEFAULT 'one-time',
        expense_type TEXT DEFAULT 'variable',
        confidence_score REAL DEFAULT 0.0,
        FOREIGN KEY (user_id) REFERENCES users (id)
    )''')
    
    # Create budgets table
    cursor.execute('''CREATE TABLE IF NOT EXISTS budgets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        category TEXT NOT NULL,
        amount INTEGER NOT NULL,
        month INTEGER,
        year INTEGER,
        FOREIGN KEY (user_id) REFERENCES users (id)
    )''')
    
    db.commit()
    db.close()
    print("✅ Database initialized!")

# ================= CATEGORIZATION =================

def categorize(note, amount=None, transaction_type='expense'):
    """Enhanced categorization with transaction type awareness"""
    note = note.lower()
    
    # If it's an income transaction, check for income keywords first
    if transaction_type == 'income' or any(word in note for word in ["salary", "income", "credited", "received", "refund", "bonus", "gift", "freelance"]):
        return "Income"
    
    # Existing expense categories
    categories = {
        "Food & Dining": ["zomato", "swiggy", "food", "restaurant", "cafe", "pizza", "burger", "lunch", "dinner", "groceries"],
        "Travel": ["uber", "ola", "rapido", "metro", "bus", "train", "fuel", "petrol", "diesel", "taxi", "flight"],
        "Shopping": ["amazon", "flipkart", "myntra", "shopping", "clothes", "shoes", "electronics", "gadget"],
        "Bills & Utilities": ["rent", "electricity", "bill", "water", "wifi", "internet", "recharge", "mobile", "gas"],
        "Entertainment": ["netflix", "prime", "hotstar", "movie", "cinema", "spotify", "music", "game", "sports"],
        "Health": ["doctor", "medicine", "hospital", "pharmacy", "health", "gym", "fitness"],
        "Education": ["course", "udemy", "coursera", "book", "college", "fees", "exam", "tuition"],
        "Investment": ["mutual fund", "stock", "sip", "investment", "fd", "fixed deposit"],
        "Emergency": ["emergency", "medical", "repair", "urgent"],
        "Subscription": ["subscription", "membership", "annual", "renewal"],
        "Vacation": ["hotel", "resort", "booking", "agoda", "makemytrip", "goibibo", "cleartrip", "airbnb", "trivago", "expedia", "yatra", "ixigo", "trip", "vacation", "holiday", "tour", "travel", "journey", "adventure"]
    }
    
    for category, keywords in categories.items():
        if any(word in note for word in keywords):
            return category
    
    return "Other"

# ================= AUTO-DETECTION FUNCTIONS =================

def detect_expense_type(note, amount, category):
    """Automatically detect if expense is fixed, variable, or discretionary"""
    note = note.lower()
    amount = safe_float(amount)
    
    # Variable Essentials (NEEDS)
    essential_keywords = [
        'grocery', 'groceries', 'vegetables', 'milk', 'bread', 'eggs',
        'medicine', 'doctor', 'hospital', 'clinic', 'prescription',
        'electricity', 'water bill', 'gas bill', 'mobile recharge',
        'bus pass', 'train pass', 'fuel', 'petrol', 'diesel'
    ]
    
    # Discretionary (WANTS)
    discretionary_keywords = [
        'zomato', 'swiggy', 'restaurant', 'cafe', 'pizza', 'burger',
        'amazon', 'flipkart', 'myntra', 'shopping', 'clothes',
        'netflix', 'prime', 'movie', 'cinema', 'party', 'alcohol',
        'uber', 'ola', 'taxi', 'hotel', 'resort', 'vacation'
    ]
    
    if any(word in note for word in essential_keywords):
        return 'essential'
    elif any(word in note for word in discretionary_keywords):
        return 'discretionary'
    elif category in ['Bills & Utilities', 'Rent', 'Education', 'Health', 'Investment']:
        return 'essential'
    elif category in ['Food & Dining', 'Entertainment', 'Shopping', 'Travel', 'Vacation']:
        return 'discretionary'
    else:
        return 'variable'

def detect_frequency(user_id, note, amount, category):
    """Detect if transaction is one-time or recurring based on patterns"""
    db = None
    try:
        db = get_db()
        amount = safe_float(amount)
        
        note_lower = note.lower()
        recurring_keywords = ['subscription', 'monthly', 'rent', 'emi', 'insurance', 
                              'netflix', 'prime', 'spotify', 'gym', 'wifi', 'internet']
        
        if any(keyword in note_lower for keyword in recurring_keywords):
            similar = db.execute(
                """SELECT COUNT(*) FROM transactions 
                   WHERE user_id = ? AND category = ? AND ABS(amount - ?) <= ? 
                   AND date >= date('now', '-60 days')""",
                (user_id, category, amount, amount * 0.1)
            ).fetchone()[0]
            
            if similar >= 1:
                return 'monthly', 0.85
            return 'monthly', 0.7
        
        # Check historical patterns
        similar_count = db.execute(
            """SELECT COUNT(*) FROM transactions 
               WHERE user_id = ? AND category = ? AND ABS(amount - ?) <= ? 
               AND date >= date('now', '-90 days')""",
            (user_id, category, amount, amount * 0.1)
        ).fetchone()[0]
        
        if similar_count >= 2:
            return 'monthly', 0.75
        elif similar_count == 1:
            return 'one-time', 0.6
        else:
            return 'one-time', 0.8
            
    except Exception as e:
        print(f"Error in detect_frequency: {e}")
        return 'one-time', 0.5
    finally:
        if db:
            db.close()

def analyze_transaction_pattern(user_id):
    """Analyze all transactions to identify recurring patterns"""
    db = None
    try:
        db = get_db()
        
        transactions = db.execute(
            """SELECT * FROM transactions WHERE user_id = ? AND transaction_type = 'expense'
               ORDER BY date DESC""",
            (user_id,)
        ).fetchall()
        
        patterns = defaultdict(list)
        for t in transactions:
            amount = safe_float(t['amount'])
            key = f"{t['category']}_{amount}"
            patterns[key].append(t['date'])
        
        recurring_patterns = []
        for key, dates in patterns.items():
            if len(dates) >= 2:
                try:
                    date_objs = []
                    for d in dates:
                        try:
                            date_objs.append(datetime.strptime(d, '%Y-%m-%d %H:%M:%S'))
                        except:
                            try:
                                date_objs.append(datetime.strptime(d, '%Y-%m-%d'))
                            except:
                                pass
                    
                    if len(date_objs) >= 2:
                        avg_diff = 0
                        for i in range(1, len(date_objs)):
                            avg_diff += (date_objs[i] - date_objs[i-1]).days
                        avg_diff = avg_diff / (len(date_objs) - 1)
                        
                        if 25 <= avg_diff <= 35:
                            category, amount = key.split('_')
                            recurring_patterns.append({
                                'category': category,
                                'amount': safe_float(amount),
                                'frequency': 'monthly',
                                'confidence': 0.85
                            })
                        elif 6 <= avg_diff <= 8:
                            category, amount = key.split('_')
                            recurring_patterns.append({
                                'category': category,
                                'amount': safe_float(amount),
                                'frequency': 'weekly',
                                'confidence': 0.8
                            })
                except Exception as e:
                    print(f"Error in analyze_transaction_pattern: {e}")
                    pass
        
        return recurring_patterns
        
    except Exception as e:
        print(f"Error in analyze_transaction_pattern: {e}")
        return []
    finally:
        if db:
            db.close()

def auto_update_transaction_flags(user_id):
    """Automatically update all transactions with flags"""
    db = None
    try:
        db = get_db()
        
        transactions = db.execute(
            "SELECT * FROM transactions WHERE user_id = ?",
            (user_id,)
        ).fetchall()
        
        updated = 0
        for t in transactions:
            expense_type = detect_expense_type(t['note'], t['amount'], t['category'])
            frequency, confidence = detect_frequency(user_id, t['note'], t['amount'], t['category'])
            is_recurring = 1 if frequency != 'one-time' else 0
            
            db.execute(
                """UPDATE transactions 
                   SET expense_type = ?, frequency = ?, is_recurring = ?, confidence_score = ?
                   WHERE id = ?""",
                (expense_type, frequency, is_recurring, confidence, t['id'])
            )
            updated += 1
        
        db.commit()
        return updated
        
    except Exception as e:
        print(f"Error in auto_update_transaction_flags: {e}")
        if db:
            db.rollback()
        return 0
    finally:
        if db:
            db.close()

# ================= SMART FORECAST =================

def smart_forecast_spending(user_id, transactions):
    """Intelligent forecast that automatically detects patterns"""
    
    if len(transactions) < 5:
        return {
            'can_forecast': False,
            'message': f"Add {5 - len(transactions)} more transaction(s) to enable smart forecast"
        }
    
    # Identify recurring patterns
    recurring_patterns = analyze_transaction_pattern(user_id)
    
    # Calculate recurring monthly expenses
    monthly_recurring = 0.0
    weekly_recurring = 0.0
    
    for pattern in recurring_patterns:
        amount = safe_float(pattern.get('amount', 0))
        frequency = pattern.get('frequency', 'one-time')
        
        if frequency == 'monthly':
            monthly_recurring += amount
        elif frequency == 'weekly':
            weekly_recurring += amount * 4
    
    # Calculate daily averages from last 30 days
    thirty_days_ago = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    recent_transactions = []
    
    for t in transactions:
        try:
            if t.get('date'):
                t_date = datetime.strptime(str(t['date']), '%Y-%m-%d %H:%M:%S')
                if t_date >= datetime.strptime(thirty_days_ago, '%Y-%m-%d %H:%M:%S'):
                    recent_transactions.append(t)
        except:
            recent_transactions.append(t)
    
    # Calculate daily discretionary spending
    if recent_transactions:
        days_with_data = len(set([t.get('date', '')[:10] for t in recent_transactions]))
        days_with_data = max(1, days_with_data)
        
        daily_discretionary = 0.0
        for t in recent_transactions:
            expense_type = t.get('expense_type', 'variable')
            if expense_type == 'discretionary':
                amount = safe_float(t.get('amount', 0))
                daily_discretionary += amount / days_with_data
        
        discretionary_forecast = daily_discretionary * 30
    else:
        discretionary_forecast = 0.0
    
    # Calculate one-time average (spread over 3 months)
    one_time_transactions = [t for t in transactions if t.get('frequency') == 'one-time']
    total_one_time = 0.0
    for t in one_time_transactions:
        total_one_time += safe_float(t.get('amount', 0))
    
    avg_one_time_monthly = total_one_time / 3.0 if one_time_transactions else 0.0
    
    # Smart forecast - all values are now floats
    total_forecast = monthly_recurring + weekly_recurring + discretionary_forecast + avg_one_time_monthly
    
    # Breakdown for UI
    breakdown = {
        'recurring_fixed': monthly_recurring,
        'recurring_weekly': weekly_recurring,
        'discretionary': discretionary_forecast,
        'one_time_avg': avg_one_time_monthly,
        'total': total_forecast
    }
    
    # Determine trend
    total_recent = 0.0
    for t in recent_transactions:
        total_recent += safe_float(t.get('amount', 0))
    
    if recent_transactions:
        days_count = len(recent_transactions)
        last_month_avg = total_recent / (days_count / 30.0) if days_count > 0 else 0
    else:
        last_month_avg = 0
    
    if last_month_avg > 0:
        if total_forecast < last_month_avg:
            trend = "decreasing"
            message = f"Good news! Your spending is decreasing. Estimated monthly expenses: ₹{total_forecast:.0f}"
        elif total_forecast > last_month_avg:
            trend = "increasing"
            message = f"Your spending is trending upward. Consider reviewing discretionary expenses."
        else:
            trend = "stable"
            message = f"Your spending pattern is stable. Estimated monthly expenses: ₹{total_forecast:.0f}"
    else:
        trend = "stable"
        message = f"Estimated monthly expenses: ₹{total_forecast:.0f}"
    
    return {
        'can_forecast': True,
        'total_forecast': total_forecast,
        'breakdown': breakdown,
        'trend': trend,
        'message': message,
        'recurring_count': len(recurring_patterns)
    }

# ================= PATTERN DISCOVERY =================

def get_spending_patterns(transactions):
    """Advanced pattern discovery using K-Means clustering"""
    if len(transactions) < 3:
        return {
            'pattern': "Insufficient Data",
            'recommendation': f"Add {3 - len(transactions)} more transaction(s)",
            'advice': "Add more transactions to see your spending pattern"
        }
    
    amounts = np.array([safe_float(row['amount']) for row in transactions]).reshape(-1, 1)
    n_clusters = min(2, len(transactions))
    
    try:
        kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10)
        kmeans.fit(amounts)
        
        avg_spend = float(np.mean(amounts))
        std_spend = float(np.std(amounts)) if len(transactions) > 1 else 0
        
        if avg_spend < 200:
            pattern = "Conservative Spender 🐢"
            advice = "You're keeping expenses low! Consider investing the surplus."
        elif avg_spend < 1000:
            pattern = "Balanced Spender ⚖️"
            advice = "Your spending is well-balanced."
        else:
            pattern = "High Spender 💰"
            advice = "You have high spending habits. Review your largest expenses."
        
        if std_spend > avg_spend * 0.5 and len(transactions) > 1:
            pattern += " (Volatile)"
            advice += " Your spending varies - consider creating a budget."
        
        return {
            'pattern': pattern,
            'avg_spend': avg_spend,
            'advice': advice,
            'transaction_count': len(transactions)
        }
        
    except Exception as e:
        return {
            'pattern': "Analysis Available",
            'advice': "Basic analysis based on your transactions"
        }

# ================= ADVICE ENGINE =================

def generate_personalized_advice(user, transactions, category_data, patterns, forecast):
    """Generate personalized financial advice based on all data"""
    advice_list = []
    
    total_expense = sum(category_data.values()) if category_data else 0
    user_income = safe_float(user['income'])
    savings_rate = ((user_income - total_expense) / user_income * 100) if user_income > 0 else 0
    
    # 1. Savings advice
    if savings_rate < 20 and total_expense > 0:
        advice_list.append({
            'type': 'warning',
            'title': 'Low Savings Rate',
            'message': f'Your savings rate is only {savings_rate:.1f}%. Aim for at least 20% savings.',
            'action': 'Try to reduce discretionary spending by 10% this month.'
        })
    elif savings_rate > 30:
        advice_list.append({
            'type': 'success',
            'title': 'Great Savings!',
            'message': f'Excellent savings rate of {savings_rate:.1f}%!',
            'action': 'Consider investing your surplus in mutual funds or fixed deposits.'
        })
    
    # 2. Category-based advice
    if category_data and total_expense > 0:
        top_category = max(category_data, key=category_data.get)
        category_percentage = (category_data[top_category] / total_expense * 100)
        
        if category_percentage > 60:
            advice_list.append({
                'type': 'warning',
                'title': f'High {top_category} Spending',
                'message': f'You spend {category_percentage:.1f}% of your budget on {top_category}.',
                'action': f'Set a monthly budget for {top_category} to save more.'
            })
    
    # 3. Forecast-based advice
    if forecast and forecast.get('can_forecast') and forecast.get('trend') == 'increasing':
        advice_list.append({
            'type': 'warning',
            'title': 'Rising Spending Trend',
            'message': forecast.get('message', ''),
            'action': 'Review your spending habits to reverse this trend.'
        })
    
    # Default advice
    if not advice_list:
        if len(transactions) > 0:
            advice_list.append({
                'type': 'info',
                'title': 'You\'re on Track!',
                'message': 'Your finances look healthy. Keep monitoring your expenses.',
                'action': 'Add more transactions to get detailed insights!'
            })
        else:
            advice_list.append({
                'type': 'info',
                'title': 'Welcome to FinSmart!',
                'message': 'Start adding transactions to get personalized financial insights.',
                'action': 'Add your first transaction using the form above!'
            })
    
    return advice_list

# ================= GENERATE BUDGET =================

def generate_smart_budget(user, transactions, forecast, patterns):
    """Generate personalized budget recommendations for next month"""
    
    monthly_income = safe_float(user['income'])
    target_savings_rate = 25
    target_savings = monthly_income * (target_savings_rate / 100)
    max_spending = monthly_income - target_savings
    
    # Get category breakdown
    category_spending = {}
    for t in transactions:
        cat = t['category']
        amount = safe_float(t['amount'])
        category_spending[cat] = category_spending.get(cat, 0) + amount
    
    # Generate category budgets
    category_budgets = {}
    for category, spent in category_spending.items():
        if category == 'Income':
            continue
        if spent > max_spending * 0.3:
            suggested = int(spent * 0.8)
            category_budgets[category] = {
                'suggested': suggested,
                'current': spent,
                'change': 'reduce'
            }
        else:
            category_budgets[category] = {
                'suggested': spent,
                'current': spent,
                'change': 'maintain'
            }
    
    # Daily budget
    daily_budget = max_spending / 30 if max_spending > 0 else 0
    
    # Budget status
    if forecast.get('can_forecast'):
        predicted = safe_float(forecast.get('total_forecast', max_spending))
        if predicted > max_spending:
            budget_status = 'warning'
            budget_message = f"⚠️ Predicted spending (₹{predicted:.0f}) exceeds budget (₹{max_spending:.0f})"
        else:
            budget_status = 'good'
            budget_message = f"✅ You can save ₹{target_savings:.0f} next month!"
    else:
        budget_status = 'info'
        budget_message = "Add more transactions for personalized budget"
    
    return {
        'monthly_income': monthly_income,
        'target_savings': target_savings,
        'max_spending': max_spending,
        'daily_budget': daily_budget,
        'category_budgets': category_budgets,
        'status': budget_status,
        'message': budget_message
    }

# ================= DASHBOARD =================

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect('/login')
    
    db = None
    try:
        db = get_db()
        
        # Auto-update transaction flags
        auto_update_transaction_flags(session['user_id'])
        
        # Fetch user info
        user = db.execute(
            "SELECT * FROM users WHERE id=?",
            (session['user_id'],)
        ).fetchone()
        
        # Fetch all transactions
        data = db.execute(
            "SELECT * FROM transactions WHERE user_id=? ORDER BY date DESC",
            (session['user_id'],)
        ).fetchall()
        
        transactions_list = [dict(row) for row in data]
        
        # Calculate totals
        total_expense = 0.0
        total_income = 0.0
        
        for row in transactions_list:
            amount = safe_float(row.get('amount', 0))
            trans_type = row.get('transaction_type', 'expense')
            if trans_type == 'expense':
                total_expense += amount
            else:
                total_income += amount
        
        net_balance = safe_float(user['income']) + total_income - total_expense
        
        # Expense data
        expense_data = [row for row in transactions_list if row.get('transaction_type', 'expense') == 'expense']
        
        # Category data
        category_data = {}
        for row in expense_data:
            cat = row.get('category', 'Other')
            amount = safe_float(row.get('amount', 0))
            category_data[cat] = category_data.get(cat, 0) + amount
        
        # Savings rate
        total_income_all = safe_float(user['income']) + total_income
        if total_income_all > 0:
            savings_rate = int((max(0, total_income_all - total_expense) / total_income_all) * 100)
        else:
            savings_rate = 0
        
        # Pattern Discovery
        patterns = get_spending_patterns(expense_data)
        
        # Smart Forecast
        forecast_data = smart_forecast_spending(session['user_id'], expense_data)
        
        # Generate advice
        advice_list = generate_personalized_advice(user, expense_data, category_data, patterns, forecast_data)
        
        # Generate budget
        budget = generate_smart_budget(user, expense_data, forecast_data, patterns)
        
        # Monthly trend data
        monthly_data = {}
        for row in transactions_list:
            try:
                if row.get('date'):
                    date = datetime.strptime(row['date'], '%Y-%m-%d %H:%M:%S')
                    month_key = date.strftime('%Y-%m')
                    amount = safe_float(row.get('amount', 0))
                    trans_type = row.get('transaction_type', 'expense')
                    if trans_type == 'expense':
                        monthly_data[month_key] = monthly_data.get(month_key, 0) - amount
                    else:
                        monthly_data[month_key] = monthly_data.get(month_key, 0) + amount
            except:
                pass
        
        # Category labels
        category_labels = list(category_data.keys())
        category_values = list(category_data.values())
        
        # Recent transactions
        recent_transactions = transactions_list[:10]
        
        # Current date
        current_date = datetime.now()
        today_date = current_date.strftime('%A, %B %d, %Y')
        
        # After calculating all values, convert to int
        net_balance = int(net_balance) if net_balance else 0
        total_expense = int(total_expense) if total_expense else 0
        total_income = int(total_income) if total_income else 0
        savings_rate = int(savings_rate) if savings_rate else 0
        
        return render_template(
            'dashboard_enhanced.html',
            user=user,
            balance=net_balance,
            total_expense=total_expense,
            total_income=total_income,
            savings_rate=savings_rate,
            category_data=category_data,
            category_labels=json.dumps(category_labels),
            category_values=json.dumps(category_values),
            monthly_data=json.dumps(monthly_data),
            patterns=patterns,
            forecast=forecast_data,
            advice_list=advice_list,
            recent_transactions=recent_transactions,
            transactions_count=len(transactions_list),
            today_date=today_date,
            budget=budget
        )
        
    except Exception as e:
        print(f"Dashboard error: {e}")
        flash('Error loading dashboard', 'error')
        return redirect('/login')
    finally:
        if db:
            db.close()

# ================= API ENDPOINTS =================

@app.route('/add', methods=['POST'])
def add():
    if 'user_id' not in session:
        return redirect('/login')
    
    amount = safe_int(request.form['amount'])
    note = request.form['note']
    transaction_type = request.form.get('transaction_type', 'expense')
    
    if transaction_type == 'income' and amount < 0:
        amount = abs(amount)
    
    category = categorize(note, amount, transaction_type)
    current_date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    
    db = None
    try:
        db = get_db()
        
        # Detect flags
        if transaction_type == 'expense':
            expense_type = detect_expense_type(note, amount, category)
            frequency, confidence = detect_frequency(session['user_id'], note, amount, category)
            is_recurring = 1 if frequency != 'one-time' else 0
        else:
            expense_type = 'income'
            frequency = 'one-time'
            is_recurring = 0
            confidence = 1.0
        
        db.execute(
            """INSERT INTO transactions 
               (user_id, amount, transaction_type, category, note, date, 
                expense_type, frequency, is_recurring, confidence_score) 
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (session['user_id'], amount, transaction_type, category, note, current_date,
             expense_type, frequency, is_recurring, confidence)
        )
        db.commit()
        
        if transaction_type == 'income':
            flash(f'₹{amount} added as income! 🎉', 'success')
        else:
            flash('Expense added successfully!', 'success')
            
    except Exception as e:
        print(f"Error adding transaction: {e}")
        flash('Error adding transaction', 'error')
        if db:
            db.rollback()
    finally:
        if db:
            db.close()
    
    return redirect('/dashboard')

@app.route('/delete/<int:transaction_id>')
def delete(transaction_id):
    if 'user_id' not in session:
        return redirect('/login')
    
    db = None
    try:
        db = get_db()
        db.execute(
            "DELETE FROM transactions WHERE id=? AND user_id=?",
            (transaction_id, session['user_id'])
        )
        db.commit()
        flash('Transaction deleted successfully!', 'success')
        
    except Exception as e:
        print(f"Error deleting transaction: {e}")
        flash('Error deleting transaction', 'error')
        if db:
            db.rollback()
    finally:
        if db:
            db.close()
    
    return redirect('/dashboard')

@app.route('/recategorize')
def recategorize():
    if 'user_id' not in session:
        return redirect('/login')
    
    max_retries = 3
    for attempt in range(max_retries):
        db = None
        try:
            db = get_db()
            transactions = db.execute(
                "SELECT id, note FROM transactions WHERE user_id=?",
                (session['user_id'],)
            ).fetchall()
            
            updated = 0
            for t in transactions:
                new_category = categorize(t['note'])
                db.execute(
                    "UPDATE transactions SET category=? WHERE id=?",
                    (new_category, t['id'])
                )
                updated += 1
            
            db.commit()
            
            # Update flags as well
            auto_update_transaction_flags(session['user_id'])
            
            flash(f'Re-categorized {updated} transactions!', 'success')
            break  # Success, exit retry loop
            
        except sqlite3.OperationalError as e:
            if "database is locked" in str(e) and attempt < max_retries - 1:
                print(f"Database locked, retrying... (attempt {attempt + 1})")
                time.sleep(1)  # Wait 1 second before retry
                continue
            else:
                print(f"Error in recategorize: {e}")
                flash('Error during recategorization. Please try again.', 'error')
                if db:
                    db.rollback()
        except Exception as e:
            print(f"Error in recategorize: {e}")
            flash('Error during recategorization', 'error')
            if db:
                db.rollback()
        finally:
            if db:
                db.close()
    
    return redirect('/dashboard')

@app.route('/set_goal', methods=['POST'])
def set_goal():
    if 'user_id' not in session:
        return redirect('/login')
    
    goal = safe_int(request.form['goal'])
    db = None
    try:
        db = get_db()
        db.execute(
            "UPDATE users SET goal=? WHERE id=?",
            (goal, session['user_id'])
        )
        db.commit()
        flash('Goal updated successfully!', 'success')
        
    except Exception as e:
        print(f"Error setting goal: {e}")
        flash('Error updating goal', 'error')
        if db:
            db.rollback()
    finally:
        if db:
            db.close()
    
    return redirect('/dashboard')

# ================= AUTHENTICATION ROUTES =================

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        password = request.form['password']
        confirm = request.form['confirm']
        income = safe_int(request.form['income'])
        goal = safe_int(request.form['goal'])
        
        if password != confirm:
            return render_template('register.html', error="Passwords do not match")
        
        db = None
        try:
            db = get_db()
            db.execute(
                "INSERT INTO users (name, email, password, income, goal) VALUES (?, ?, ?, ?, ?)",
                (name, email, password, income, goal)
            )
            db.commit()
            flash('Registration successful! Please login.', 'success')
            return redirect('/login')
        except sqlite3.IntegrityError:
            return render_template('register.html', error="Email already exists")
        except Exception as e:
            print(f"Registration error: {e}")
            return render_template('register.html', error="Registration failed")
        finally:
            if db:
                db.close()
    
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        
        db = None
        try:
            db = get_db()
            user = db.execute(
                "SELECT * FROM users WHERE email=? AND password=?",
                (email, password)
            ).fetchone()
            
            if user:
                session['user_id'] = user['id']
                flash('Login successful!', 'success')
                return redirect('/dashboard')
            else:
                return render_template('login.html', error="Invalid credentials")
        except Exception as e:
            print(f"Login error: {e}")
            return render_template('login.html', error="Login failed")
        finally:
            if db:
                db.close()
    
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully!', 'success')
    return redirect('/login')

@app.route('/')
def home():
    return redirect('/login')

# Initialize database on startup
if __name__ == '__main__':
    init_db()
    app.run(debug=True)