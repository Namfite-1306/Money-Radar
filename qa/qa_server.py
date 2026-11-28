import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
import sqlite3
import app
from radar import database
path=Path('data/dashboard-qa.sqlite3')
with sqlite3.connect(str(app.DB)) as src, sqlite3.connect(str(path)) as target:
 src.backup(target)
app.DB=path
app.database=lambda:database(path)
sys.argv=['app.py','--port','8771']
app.main()
