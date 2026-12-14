"""Testumgebung: eigene Wegwerf-DB, Paketpfad. Wird von jedem Test zuerst importiert."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["BOT401_DB_FILE"] = os.path.join(tempfile.mkdtemp(prefix="bot401_test_"), "bot401.db")
