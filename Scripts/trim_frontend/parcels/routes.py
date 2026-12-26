from flask import Blueprint, request, abort
from flask_security import login_required, current_user
from flask_api import ApiResult,  ApiException
from trim_db.services import *
from trim_db.schema import *
from trim_frontend import api
from .defaults import *
from .forms import *
from .utils import delete_parcel_contents, handle_parcel_update, initialize_parcel_contents
from ..scenarios.forms import *
from ..utils.logging import make_logger

import traceback
import json
import time

parcels_api = Blueprint('parcels_api', __name__)
api.use_api_errors(parcels_api)


@parcels_api.route(
    '/api/scenario/<int:scenario_id>/parcel', methods=['POST']
)
@login_required
def create_parcel(scenario_id):
    s = ScenarioService.get(scenario_id)
    if not s:
        return ApiException("Unknown Scenario")
    if not current_user.can('edit', s):
        abort(403)

    logger = make_logger('parcels_api_create')
    # form = ScenarioParcelsForm()
    try:
        parcels_data = request.form.to_dict()
        # if not parcels_data:
        #    raise ApiException("No parcels defined")

        # Create a new parcel with the form data
        p = ParcelService.create(no_commit=True)
        # form.populate_obj(p)

        if not parcels_data['name']:
            raise AssertionError("Parcel name cannot be blank.")

        p.name = parcels_data['name']
        p.description = parcels_data['desc']
        p.scenario_id = scenario_id
        p.vertices = json.loads(parcels_data['geom'])

        # Save the parcel
        ParcelService.commit()
        # Add default compartments, media and parameters
        initialize_parcel_contents(p)
        media = LAND_USE_TYPES
    except Exception as e:
        logger.error(traceback.format_exc())
        return ApiException(f"Unable to create parcel: {e}")

    return ApiResult({'parcel': p.as_serializable(), 'media': media})


@parcels_api.route(
    '/api/scenario/<int:scenario_id>/parcel', methods=['GET']
)
@login_required
def get_parcels(scenario_id):
    s = ScenarioService.get(scenario_id)
    if not s:
        raise ApiException("Unknown Scenario")
    if not current_user.can('view', s):
        abort(403)
    logger = make_logger('parcels_api_get')

    try:
        pcl_filter = request.args.get("parcels", [])
        if pcl_filter:
            pcl_filter = pcl_filter.split(",")

        p = ParcelService.get_all(scenario_id=scenario_id)
        m = LAND_USE_TYPES
        parcels = []
        media = m

        if p:
            start_time_s = time.time()
            s = p[0].scenario
            logger.info(f"Acquired scenario {s.name} in {time.time() - start_time_s} seconds")

            total_start = time.time()
            for this_p in p:
                if pcl_filter and this_p.name not in pcl_filter:
                    continue

                start_time = time.time()
                parcels.append(this_p.as_serializable())
                if isinstance(parcels[-1], str):
                    raise Exception(parcels[-1])
                logger.info(f"Acquired parcel {this_p.name} in {time.time() - start_time} seconds")
            parcels.sort(key=lambda x: x.get('name'))
            logger.info(f"Acquired all parcels in {time.time() - total_start} seconds")
    except Exception as e:
        logger.error(traceback.format_exc())
        err = ApiException(f"Unable to fetch parcels: {e}")
        err.value |= {"parcels": [], "media": None}
        raise err

    return ApiResult({
        'parcels': parcels,
        'media': media
    })


@parcels_api.route(
    '/api/scenario/<int:scenario_id>/parcel/<int:id>/update', methods=['POST']
)
@login_required
def update_parcel(id, scenario_id):
    s = ScenarioService.get(scenario_id)
    if not s:
        raise ApiException("Unknown Scenario")
    if not current_user.can('edit', s):
        abort(403)
    logger = make_logger('parcels_api_update')

    try:
        p = ParcelService.get(id=id, scenario_id=scenario_id)
        if p is None:
            abort(404)
        elif p.scenario.id != s.id:
            raise ApiException('Unknown Parcel')
        parcels_data = request.form.to_dict()
        fields = request.form.getlist('field') or []  # Can set more than one field

        rv = None
        if len(fields) == 1:
            rv = handle_parcel_update(p, parcels_data)
        else:
            rv = {}
            for field_name in fields:
                field_data = {**parcels_data, 'field': field_name}
                rv[field_name] = handle_parcel_update(p, field_data)
            rv = ApiResult({'message': 'success', **rv})

        if rv is not None:
            return rv
    except Exception as e:
        logger.error(traceback.format_exc())
        return ApiException(f"Unable to update parcel: {e}")
    return ApiResult({'message': 'success'})


@parcels_api.route('/api/scenario/<int:scenario_id>/parcel/<int:id>/delete', methods=['POST'])
@login_required
def delete_parcel(id, scenario_id):
    s = ScenarioService.get(scenario_id)
    if not s:
        return ApiException("Unknown Scenario")
    if not current_user.can('edit', s):
        abort(403)
    logger = make_logger('parcels_api_delete')
    try:
        p = ParcelService.get(id=id, scenario_id=scenario_id)
        if p is None:
            abort(404)
        if p.scenario.id != s.id:
            return ApiException('Unknown Parcel')
        # Delete Contents
        delete_parcel_contents(p)

        # Delete the specified parcel
        p = ParcelService.delete(id, no_commit=True)

        # Save the scenario
        ParcelService.commit()
    except Exception as e:
        logger.error(traceback.format_exc())
        return ApiException(f"Unable to delete parcel: {e}")

    return "success"
