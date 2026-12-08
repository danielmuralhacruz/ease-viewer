"""App local para visualizar projetos EASE Focus em 3D."""
import json
import tempfile
from pathlib import Path
from flask import Flask, render_template, request, jsonify, send_from_directory
from ease_import import read_fc3, read_report, digitize_map

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max

project_data = {
    'fc3': None, 'report_info': None, 'report_proc': None,
    'spl_grid': None, 'floor_plan': None
}

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/upload', methods=['POST'])
def upload_files():
    try:
        fc3_file = request.files.get('fc3')
        report_file = request.files.get('report')
        floor_file = request.files.get('floor')
        
        if not fc3_file:
            return jsonify({'error': 'Arquivo .fc3 é obrigatório'}), 400
        
        with tempfile.NamedTemporaryFile(delete=False, suffix='.fc3') as tmp:
            fc3_file.save(tmp.name)
            fc3_path = tmp.name
        
        fc3_data = read_fc3(fc3_path)
        project_data['fc3'] = fc3_data
        
        if report_file:
            with tempfile.NamedTemporaryFile(delete=False, suffix='.pdf') as tmp:
                report_file.save(tmp.name)
                report_path = tmp.name
            info, proc = read_report(report_path)
            project_data['report_info'] = info
            project_data['report_proc'] = proc
            
            try:
                zones = fc3_data['zones']
                spl_result, msg = digitize_map(report_path, zones)
                if spl_result:
                    project_data['spl_grid'] = spl_result
                    print(f"SPL digitalizado: {msg}")
            except Exception as e:
                print(f"Aviso ao digitalizar SPL: {e}")
        
        if floor_file:
            with tempfile.NamedTemporaryFile(delete=False, suffix=Path(floor_file.filename).suffix) as tmp:
                floor_file.save(tmp.name)
                project_data['floor_plan'] = tmp.name
        
        return jsonify(prepare_viewer_data())
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

def prepare_viewer_data():
    fc3 = project_data['fc3']
    if not fc3:
        return {'error': 'Nenhum projeto carregado'}
    
    sources = []
    for s in fc3['sources']:
        source = {
            'name': s['name'], 'kind': s['kind'],
            'position': [s['x'], s['y'], s['z']],
            'orientation': [s['hor'], s['ver']],
            'model': s.get('model', '')
        }
        if s['kind'] == 'array':
            source['splays'] = s.get('splays', [])
            source['boxCount'] = len(source['splays'])
        
        if project_data['report_proc'] and s['name'] in project_data['report_proc']:
            proc = project_data['report_proc'][s['name']]
            source['gain'] = proc['gain']
            source['delay'] = proc['delay']
        sources.append(source)
    
    zones = [{'name': z['name'], 'type': z['type'], 'bounds': {'x0': z['x0'], 'x1': z['x1'], 'y0': z['y0'], 'y1': z['y1'], 'z': z['z']}} for z in fc3['zones']]
    receivers = [{'number': r['n'], 'position': [r['x'], r['y'], r['z']], 'zone': r['zone']} for r in fc3['receivers']]
    
    spl_data = None
    if project_data['spl_grid']:
        grid = project_data['spl_grid']
        spl_data = {'grid': grid['grid'].tolist(), 'x0': grid['x0'], 'y0': grid['y0'], 'step': grid['step'], 'lo': grid['lo'], 'hi': grid['hi'], 'mean': grid['mean'], 'std': grid['std']}
    
    plan_data = None
    if fc3['plan']:
        plan = fc3['plan']
        with tempfile.NamedTemporaryFile(delete=False, suffix='.png') as tmp:
            tmp.write(plan['png'])
            plan_path = tmp.name
        plan_data = {'url': f'/static/temp/{Path(plan_path).name}', 'm_per_px': plan['m_per_px'], 'ax': plan['ax'], 'ay': plan['ay'], 'real': plan['real']}
    
    return {'sources': sources, 'zones': zones, 'receivers': receivers, 'spl': spl_data, 'plan': plan_data, 'origin': fc3['origin'], 'temperature': fc3.get('temperature', '20'), 'report_info': project_data['report_info']}

@app.route('/static/temp/<filename>')
def serve_temp(filename):
    return send_from_directory(tempfile.gettempdir(), filename)

if __name__ == '__main__':
    print("Iniciando servidor em http://localhost:5000")
    app.run(debug=True, host='0.0.0.0', port=5000)
