import os
from flask import Flask, session
from flask_admin import Admin
from flask_assets import Environment
from flask_bcrypt import Bcrypt
from flask_mail import Mail
from flask_security import Security
from flask_api import FlaskApi
from trim_db import db
from .config import init_config
from .mirc import init_app as init_mirc
from .utils.admin_views import init_admin_views
from .utils.auth import init_auth
from .utils.hotfix import patch_flask
from .utils.routes import init_routes

# Create module instances
admin = Admin()
api = FlaskApi()
assets = Environment()
bcrypt = Bcrypt()
mail = Mail()
security = Security()


def create_app(testing=False):
    # Create app and load configuration
    app = Flask(__name__)
    app.logger.info("Initializing a new TRIM.Builder-WebApp")
    init_config(app, testing=testing)

    # Initialize db module
    db.init_app(app)

    # Initialize email module
    mail.init_app(app)

    # Initialize user authentication module(s)
    init_auth(app, db, bcrypt, security)

    # Initialize api module
    api.init_app(app)

    # Initialize js/css compiler module
    assets.init_app(app)

    # Initialize routing module(s)
    init_routes(app)
    init_admin_views(app, admin)

    # Patch known issues with flask core
    patch_flask(app)

    # Add global template functions & vars
    app.jinja_env.filters['dir'] = dir

    def print_lat_lon(point):
        lat = round(point.y, 2)
        if lat < 0:
            lat = f'{abs(lat)}S'
        elif lat > 0:
            lat = f'{lat}N'
        lon = round(point.x, 2)
        if lon < 0:
            lon = f'{abs(lon)}W'
        elif lon > 0:
            lon = f'{lon}E'
        return f'{lat}, {lon}'

    app.jinja_env.filters['lat_lon'] = print_lat_lon

    app.jinja_env.globals['env_type'] = app.config['ENVIRONMENT_TYPE']

    init_mirc(app)

    @app.context_processor
    def inject_template_globals():
        return dict(site_name="webTRIM.FaTE")


    @app.before_request
    def check_session():
        """
        Avoiding session weirdness by logging users out on new deployments
        """
        deploy_hash = os.getenv('DEPLOY_HASH')
        if not deploy_hash:
            return
        elif deploy_hash != session.get("DEPLOY_HASH"):
            session.clear()
            session["DEPLOY_HASH"] = deploy_hash


    if not testing:
        from .utils.auth import define_superusers
        app.logger.info("Initializing default superusers")
        with app.app_context():
            define_superusers(app, security)

        from .utils.assets import register_assets
        app.logger.info("Building static assets")
        with app.app_context():
            register_assets(assets)

    return app
