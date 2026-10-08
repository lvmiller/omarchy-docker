import argparse
import importlib
import json
from pathlib import Path
from common import Context

parser = argparse.ArgumentParser()
parser.add_argument('--container', required=True)
parser.add_argument('--origin', required=True)
parser.add_argument('--user', required=True)
parser.add_argument('--password-file', required=True)
parser.add_argument('--case', choices=['inventory', 'clipboard', 'audio', 'webcam'], required=True)
args = parser.parse_args()
ctx = Context(args.container, args.origin, args.user, args.password_file)
try:
    ctx.prepare()
    if args.case == 'inventory':
        print(ctx.guest("id; command -v wl-copy wl-paste ffmpeg pactl parec paplay selkies; pacman -Q selkies; /opt/selkies/bin/python -c 'import importlib.metadata as m; print([(p,m.version(p)) for p in (\"pixelflux\",\"pcmflux\")])'; pactl info; v4l2-ctl --device=/dev/video10 --all").decode(), flush=True)
    else:
        evidence = importlib.import_module(args.case).run(ctx)
        payload = {'scope': 'Real guest backend protocols only; generated media fixtures, not physical browser devices', 'case': args.case, 'evidence': evidence}
        Path('validation/backend-' + args.case + '.json').write_text(json.dumps(payload, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        print(json.dumps(payload, ensure_ascii=False), flush=True)
        assert evidence.get('status') != 'failed', evidence.get('failure', 'Backend verification failed')
finally:
    ctx.close()
