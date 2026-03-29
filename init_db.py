# update_db_auto.py
import sqlite3

conn = sqlite3.connect("database.db")
cursor = conn.cursor()

# Add new columns for auto-detection
try:
    cursor.execute("ALTER TABLE transactions ADD COLUMN is_recurring BOOLEAN DEFAULT 0")
    print("✓ Added is_recurring column")
except: pass

try:
    cursor.execute("ALTER TABLE transactions ADD COLUMN frequency TEXT DEFAULT 'one-time'")
    print("✓ Added frequency column")
except: pass

try:
    cursor.execute("ALTER TABLE transactions ADD COLUMN expense_type TEXT DEFAULT 'variable'")
    print("✓ Added expense_type column")
except: pass

try:
    cursor.execute("ALTER TABLE transactions ADD COLUMN confidence_score REAL DEFAULT 0.0")
    print("✓ Added confidence_score column")
except: pass

conn.commit()
conn.close()
print("✅ Database updated!")