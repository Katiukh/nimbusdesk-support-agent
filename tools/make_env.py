"""Generate private demo credentials only when .env does not already exist."""
from pathlib import Path
import os,secrets
p=Path('.env')
if not p.exists():
    keys=['POSTGRES_PASSWORD','ALICE_TOKEN','ANTON_TOKEN','OLGA_TOKEN','BORIS_TOKEN','TOOLS_WRITE_TOKEN']
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f:
        for k in keys:f.write(f'{k}={secrets.token_hex(24)}\n')
    print('Created .env (private); do not commit it.')
else:print('Existing .env retained.')
