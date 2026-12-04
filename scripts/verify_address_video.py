"""Task 5 verification. Default never calls DeepSeek or modifies company tables."""
import argparse
import os
import shutil
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extension-dir')
    parser.add_argument('--live',action='store_true',help='explicit opt-in: real LLM, DB writes and upload')
    parser.add_argument('--company')
    parser.add_argument('--limit',type=int,default=1)
    parser.add_argument('--server',default='http://127.0.0.1:8000')
    parser.add_argument('--output',default='address_results_live.json')
    parser.add_argument('--video-qa',action='store_true',help='decode fixture WebM and verify visible effects; requires ffmpeg/ffprobe')
    args = parser.parse_args(argv)
    if args.video_qa and not all(shutil.which(name) for name in ('ffmpeg','ffprobe')):
        parser.error('--video-qa requires ffmpeg and ffprobe on PATH')
    env = dict(os.environ)
    if args.extension_dir:
        env['QWFV_TEST_EXTENSION_DIR'] = str(Path(args.extension_dir).resolve())
    tests = ['tests/test_task5_delivery.py','tests/test_address_demo.py','tests/test_address_entry.py','tests/test_capture_address_video.py',
             'tests/test_address_entry_browser.py','tests/test_address_video_browser.py',
             'tests/test_address_video_fix_regressions.py','tests/test_address_network_workers.py']
    if args.video_qa:
        tests.append('tests/test_address_video_visual.py')
    local = subprocess.run([sys.executable,'-m','pytest',*tests,'-q'],cwd=ROOT,env=env)
    if local.returncode:
        return local.returncode
    print('VIDEO QA: '+('PASSED (decoded fixture WebM)' if args.video_qa else 'NOT RUN (use --video-qa)'))
    if args.live:
        if not args.extension_dir or not args.company or args.limit < 1:
            parser.error('--live requires --extension-dir, --company and positive --limit')
        return subprocess.run([sys.executable,'capture_address_video.py','--extension-dir',args.extension_dir,
            '--company',args.company,'--limit',str(args.limit),'--server',args.server,'--output',args.output],
            cwd=ROOT,env=env).returncode
    print('LOCAL ADDRESS VIDEO CHECKS PASSED (no live Magento/DeepSeek acceptance)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
