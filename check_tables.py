import sqlite3

def check():
    conn = sqlite3.connect('test_manual.db')
    cursor = conn.cursor()
    cursor.execute("SELECT version_num FROM alembic_version")
    print("Alembic version:", cursor.fetchall())
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    print("Tables:", [r[0] for r in cursor.fetchall()])
    conn.close()

if __name__ == '__main__':
    check()
