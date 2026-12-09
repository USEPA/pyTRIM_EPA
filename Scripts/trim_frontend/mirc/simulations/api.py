import os
import pandas as pd
import tempfile
import time
from flask import request, abort, current_app
from flask_security import login_required, current_user
from werkzeug.datastructures import MultiDict
from trim_db.services import ScenarioService, MircSimulationService
from trim_frontend import api, db
from .forms import MircSimulationForm as SimulationForm
from .utils import make_report


mirc_simulation_api = api.Blueprint('mirc_simulation_api', __name__)


@mirc_simulation_api.route(
    '/api/scenario/<int:trim_scenario_id>/mirc/simulation/', methods=['POST']
)
@login_required
@api.csrf_exempt
def create_simulation(trim_scenario_id):
    trim_scenario = ScenarioService.get(trim_scenario_id)
    if not current_user.can('view', trim_scenario):
        abort(403)

    try:
        form = SimulationForm(
            formdata=MultiDict(dict(request.json))
        )
    except Exception:
        form = SimulationForm()

    simulations = MircSimulationService.from_form(trim_scenario, form)
    db.session.commit()

    MircSimulationService.update_simulation_names(trim_scenario)  # make sure numbering is correct

    if len(simulations) == 1:
        return {'simulation_id': simulations[0].id}
    else:
        return {'simulation_ids': [s.id for s in simulations]}


@mirc_simulation_api.route(
    '/api/scenario/<int:trim_scenario_id>/mirc/simulation'
)
@login_required
def get_simulations(trim_scenario_id):
    trim_scenario = ScenarioService.get(trim_scenario_id)
    if not current_user.can('view', trim_scenario):
        abort(403)

    f = request.args.get('format', 'json')
    if f == 'xlsx':
        EXCEL_SHEET_NAME_CHAR_LIMIT = 31

        with tempfile.TemporaryDirectory() as tmpdir:
            n = f'{trim_scenario.name}_Risk_Simulations.xlsx'
            n = n.replace('/', '_').replace('\\', '_')
            n = n.replace('(', '_').replace(')', ')')
            n = n.replace(',', '-').replace(';', '-')
            n = n.replace(' ', '_')
            filepath = os.path.join(tmpdir, n)
            with pd.ExcelWriter(filepath) as writer:
                for simulation in trim_scenario.mirc_simulations:
                    try:
                        results = MircSimulationService(simulation).run_pathways()
                    except Exception:
                        import traceback
                        traceback.print_exc()
                        continue

                    try:
                        report = make_report(results)
                    except Exception:
                        import traceback
                        traceback.print_exc()
                        continue

                    if not isinstance(report, list):
                        report = [report]

                    base_sheet_name = f'({simulation.name.replace("Simulation", "").strip()}) {simulation.chemical.name}'
                    for i, df in enumerate(report, start=1):
                        if i > 2:
                            suffix = f' (Metadata {i})'
                        elif i > 1:
                            suffix = ' (Metadata)'
                        else:
                            suffix = ''
                        max_base_len = EXCEL_SHEET_NAME_CHAR_LIMIT - len(suffix)
                        if len(base_sheet_name) > max_base_len:
                            max_base_len -= 3
                            suffix = '...' + suffix
                        sheet_name = base_sheet_name[:max_base_len] + suffix
                        try:
                            df.to_excel(
                                writer,
                                sheet_name=sheet_name[:EXCEL_SHEET_NAME_CHAR_LIMIT],
                                index=False,
                                header=(i < 2)
                            )
                        except Exception:
                            import traceback
                            traceback.print_exc()

            return api.FileResult(filepath)

    start = time.time()
    sims = []
    for sim in trim_scenario.mirc_simulations:
        s = sim.as_serializable()
        try:
            pathways = MircSimulationService(sim).run_pathways()['results']
            if 'error' not in pathways:
                primary_path = None
                for path, results in pathways.items():
                    if path == 'total' or results['risk'] is None:
                        continue
                    if primary_path is None or results['risk']['Lifetime']['intake'].magnitude > primary_path[1]:
                        primary_path = (path, results['risk']['Lifetime']['intake'].magnitude)
                s['primaryPathway'] = primary_path[0].replace('_', ' ').title() if primary_path is not None else None
        except Exception:
            import traceback; traceback.print_exc()
            pass
        sims.append(s)
    current_app.logger.info(f"Acquired MIRC simulations in {time.time() - start} seconds")

    return api.Result({
        'simulations': sims
    })


@mirc_simulation_api.route(
    '/api/scenario/<int:trim_scenario_id>/mirc/simulation/<int:simulation_id>'
)
@login_required
def get_results(trim_scenario_id, simulation_id):
    trim_scenario = ScenarioService.get(trim_scenario_id)
    if not current_user.can('view', trim_scenario):
        abort(403)

    simulation = [
        s for s in trim_scenario.mirc_simulations if s.id == simulation_id
    ]

    if not simulation:
        raise Exception('The requested simulation does not exist')

    simulation = simulation[0]

    start = time.time()
    try:
        results = MircSimulationService(simulation).run_pathways()
        current_app.logger.info(f"Acquired MIRC simulation in {time.time() - start} seconds")
    except Exception:
        import traceback
        current_app.logger.info(f"MIRC simulation errored out after {time.time() - start} seconds")
        traceback.print_exc()
        raise

    f = request.args.get('format', 'json')
    if f == 'xlsx':
        with tempfile.TemporaryDirectory() as tmpdir:
            try:
                report = make_report(results)
            except Exception:
                import traceback
                traceback.print_exc()
                raise

            if not isinstance(report, list):
                report = [report]

            n = f'{trim_scenario.name}_{simulation.name}_{simulation.chemical.name}.xlsx'
            n = n.replace('/', '_').replace('\\', '_')
            n = n.replace('(', '_').replace(')', ')')
            n = n.replace(',', '-').replace(';', '-')
            n = n.replace(' ', '_')
            filepath = os.path.join(tmpdir, n)
            with pd.ExcelWriter(filepath) as writer:
                for i, df in enumerate(report, start=1):
                    if i > 1:
                        sheet_name = f'Metadata'
                    else:
                        sheet_name = 'Results'
                    df.to_excel(writer, sheet_name=sheet_name, index=False, header=(i < 2))

            return api.FileResult(filepath)
    else:
        from trim_db.schema.utils.serialize import serialize
        return serialize(results)


@mirc_simulation_api.route(
    '/api/scenario/<int:trim_scenario_id>/mirc/simulation/<int:id>', methods=['DELETE']
)
@login_required
def delete_simulation(trim_scenario_id, id):
    trim_scenario = ScenarioService.get(trim_scenario_id)
    if not current_user.can('view', trim_scenario):
        abort(403)

    simulation = MircSimulationService.get(id)
    if not simulation:
        return api.Result({
            'success': True
        })

    MircSimulationService.delete(simulation)
    MircSimulationService.update_simulation_names(trim_scenario)  # make sure numbering is correct

    return api.Result({
        'success': True
    })
