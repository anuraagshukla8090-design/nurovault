import sqlite3

def fix_db():
    conn = sqlite3.connect('./data/neuronvault.db')
    cur = conn.cursor()
    rows = cur.execute('SELECT id, root_path FROM workspaces').fetchall()
    
    for row in rows:
        ws_id, path = row
        if '"' in path:
            new_path = path.split('"')[1]
            cur.execute('UPDATE workspaces SET root_path = ? WHERE id = ?', (new_path, ws_id))
            print(f"Fixed {ws_id}: {new_path}")
            
    conn.commit()
    conn.close()
    
if __name__ == '__main__':
    fix_db()
