"""Explicit runtime settings, shared by Docker and isolated evaluation services."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def configure(name=None):
    import yaml
    import app.config as c
    name = name or os.getenv('NIMBUS_CONFIG', 'baseline')
    if name not in ('baseline', 'candidate'):
        raise ValueError('Unknown configuration')
    common = yaml.safe_load((ROOT/'configs/common.yaml').read_text())
    override = yaml.safe_load((ROOT/f'configs/{name}.yaml').read_text())
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(common.get(key), dict):
            common[key].update(value)
        else:
            common[key] = value
    c.CONFIG.clear()
    c.CONFIG.update(common)
    for env, key in [('NIMBUS_DB_HOST','host'), ('NIMBUS_DB_PORT','port'), ('NIMBUS_DATABASE','dbname'), ('NIMBUS_DB_USER','user')]:
        if env in os.environ:
            c.DB_CONFIG[key] = int(os.environ[env]) if key == 'port' else os.environ[env]
    if 'NIMBUS_TOOLS_URL' in os.environ:
        c.TOOLS_BASE_URL = os.environ['NIMBUS_TOOLS_URL']
    if 'NIMBUS_LLM_URL' in os.environ:
        c.LLM_BASE_URL = os.environ['NIMBUS_LLM_URL']
    return c


def main():
    import json
    import uvicorn
    c = configure()
    kind = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv)>2 else (8000 if kind == 'agent' else 8002)
    if kind == 'agent':
        from app.main import app
        filename = os.getenv('NIMBUS_EVAL_CONTEXT')
        if filename:
            if not str(c.DB_CONFIG['dbname']).startswith('nimbus_eval_'):
                raise RuntimeError('Context recorder restricted to synthetic evaluation DB')
            import app.agent as agent
            original = agent.call_llm
            async def recorded(*args, **kwargs):
                messages = kwargs.get('messages', args[0] if args else [])
                with open(filename, 'a', encoding='utf-8') as f:
                    f.write(json.dumps({'messages': messages}, ensure_ascii=False, default=str)+'\n')
                return await original(*args, **kwargs)
            agent.call_llm = recorded
    elif kind == 'tools':
        from tools_service.main import app
    else:
        raise ValueError(kind)
    uvicorn.run(app, host=os.getenv('NIMBUS_BIND', '127.0.0.1'), port=port, log_level='warning')

if __name__ == '__main__':
    main()
