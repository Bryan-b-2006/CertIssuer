"""
extensions.py — Flask extension singletons
===========================================
Created here (unbound) and initialised in the app factory so that
any module can import them without circular imports.
"""

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect

csrf = CSRFProtect()
migrate = Migrate()
limiter = Limiter(key_func=get_remote_address)
