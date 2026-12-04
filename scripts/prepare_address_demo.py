"""Create uniquely named Task 5 demo CSV; never contacts DB, server or DeepSeek."""
import argparse
import csv
from datetime import datetime, timezone
import io
import logging
import os
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
LOG=logging.getLogger('prepare_address_demo')


def prepare_demo(run_label, output, source=ROOT/'task5_demo_companies.csv'):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}',run_label):
        raise ValueError('run label must be 1–48 ASCII letters/digits/underscore/hyphen')
    LOG.debug('[task5.demo] preparing label=%s source=%s',run_label,source)
    reader=csv.DictReader(io.StringIO(Path(source).read_text(encoding='utf-8-sig')),delimiter=';')
    headers=reader.fieldnames
    rows=list(reader)
    for row in rows:
        row['Company Name']=row['Company Name'].removesuffix('demo')+run_label
    buffer=io.StringIO(newline='')
    writer=csv.DictWriter(buffer,fieldnames=headers,delimiter=';',lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    content=buffer.getvalue()
    # Validate with the exact importer contract; importing company_data does no DB IO.
    if str(ROOT) not in sys.path:
        sys.path.insert(0,str(ROOT))
    from company_data import parse_company_csv
    parsed=parse_company_csv(content.encode('utf-8'))
    target=Path(output)
    target.parent.mkdir(parents=True,exist_ok=True)
    try:
        with target.open('x',encoding='utf-8',newline='') as stream:
            stream.write(content)
    except FileExistsError:
        LOG.warning('[task5.demo] destination already exists; no data overwritten: %s',target)
        raise
    LOG.info('[task5.demo] CSV ready: %s (rows=%d); import explicitly through /upload_companies',target,len(parsed))
    for row in parsed:
        LOG.info('[task5.demo] company: %s',row['company_name'])
    return parsed


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-label',default=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    parser.add_argument('--output')
    args=parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging,os.getenv('QWFV_LOG_LEVEL','INFO').upper(),logging.INFO),
                        format='%(levelname)s %(message)s')
    output=args.output or ROOT/'address_videos'/('demo-companies-'+args.run_label+'.csv')
    try:
        prepare_demo(args.run_label,output)
        return 0
    except (ValueError,OSError) as exc:
        LOG.error('[task5.demo] cannot prepare CSV: %s',exc)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
