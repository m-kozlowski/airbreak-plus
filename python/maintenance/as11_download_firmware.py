#!/usr/bin/env python3
"""Fetch firmware variants through AirbreakDownload and extract each OTA from NOR."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit

PYTHON_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PYTHON_DIR))
from lib.as11_nor import As11NorImage

# OTA suffix candidates from the ResScan variant catalog; availability is
# established by downloading, not by the catalog entry.
VARIANT_SUFFIXES = {
    1: 'CPAP', 2: 'Elite', 3: 'AutoSet',
    5: 'VAutoEU', 6: 'VAutoAmericas', 7: 'VAutoGermany',
    8: 'VPAPSAmericas', 9: 'VPAPSGermany', 10: 'VPAPST',
    11: 'VPAPSTAmericas', 12: 'AutoCSSleep',
}
KNOWN_PACKAGES = {
    '06.5.1.0': ('FG20.10', '503c45f89'),
    '08.6.1.0': ('FG22.4', '8aa49d799'),
    '10.7.0.0': ('FG24.3', '5117f25db'),
    '11.8.0.0': ('FG25.4', 'a65babae1'),
    '13.8.2.0': ('FG27.4', '85965b658'),
    '14.8.3.0': ('FG27.5', '81371a5ed'),
    '15.8.4.0': ('FG28.2', '791777c3b'),
    '16.8.5.0': ('FG29.2', '9cd562102'),
    '17.8.6.0': ('FG30.1', '6c36d978a'),
    '18.8.7.0': ('FG31.0', '2d0405660'),
    '19.8.8.0': ('FG32.0', 'dced143ae'),
}


def requested_jobs(args):
    if args.urls:
        urls = list(dict.fromkeys(line.strip() for line in args.urls.read_text(encoding='utf-8').splitlines()
                                 if line.strip() and not line.lstrip().startswith('#')))
        entries = [(url, url) for url in urls]
    else:
        if not args.version or not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', args.version):
            raise ValueError('supply the full release, e.g. 17.8.6.0, or --urls FILE')
        known_package, known_git = KNOWN_PACKAGES.get(args.version, (None, None))
        git = known_git if args.git is None else args.git
        if not git or not re.fullmatch(r'[0-9a-fA-F]{7,40}', git):
            raise ValueError('--git must contain the firmware git identifier')
        packages = args.package
        if not packages:
            # Observed FG generations are data_version + 13. Revisions are
            # independent: try .0/.1/.2 as candidates, never as a verified map.
            major = int(args.version.split('.')[0]) + 13
            packages = [known_package] if known_package else [f'FG{major}.0', f'FG{major}.1', f'FG{major}.2']
        if any(not re.fullmatch(r'FG\d+\.\d+', item) for item in packages):
            raise ValueError('--package expects FG<number>.<revision>')
        variants = args.vids or list(VARIANT_SUFFIXES)
        entries = []
        for vid in dict.fromkeys(variants):
            if vid not in VARIANT_SUFFIXES:
                raise ValueError(f'no suffix for VID {vid}; use --urls for an explicit URL')
            for package in dict.fromkeys(packages):
                filename = f'{package}-{git.lower()}-CS04600.{args.version}.{vid:02d}.00.{VARIANT_SUFFIXES[vid]}.ota'
                entries.append((vid, args.server.rstrip('/') + '/' + filename))
    if not entries:
        raise ValueError('URL list is empty')
    jobs = []
    filenames = set()
    for variant, url in entries:
        parsed = urlsplit(url)
        filename = Path(parsed.path).name
        if parsed.scheme != 'http' or not parsed.hostname or filename in ('', '.', '..'):
            raise ValueError(f'expected an HTTP URL with a filename: {url}')
        filename = str(Path(filename).with_suffix('.abc'))
        if filename in filenames:
            raise ValueError(f'two URLs would write {filename}')
        filenames.add(filename)
        jobs.append({'variant': variant, 'url': url, 'file': filename, 'state': 'pending'})
    return jobs


def run_tool(tool, device, *arguments, capture=False):
    command = [sys.executable, str(PYTHON_DIR / tool), '-d', device, *arguments]
    try:
        return subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE if capture else None,
                              stderr=subprocess.PIPE if capture else None).stdout
    except subprocess.CalledProcessError as exc:
        if capture:
            raise RuntimeError(exc.stderr.strip() or str(exc)) from exc
        raise


def config_json(device, *arguments):
    response = json.loads(run_tool('as11_config.py', device, *arguments, capture=True))
    if 'error' in response:
        raise RuntimeError(f"{arguments[0]}: {response['error']}")
    return response


def rpc(device, method, value=None):
    arguments = [method, 'AirbreakDownload']
    if value is not None:
        arguments += [json.dumps(value), '--type', 'json']
    response = config_json(device, *arguments)
    return response['result']['AirbreakDownload']


def detect_server(device):
    host = config_json(device, 'get', 'ServiceHost')['result']['ServiceHost']
    match = re.fullmatch(r'gsm([0-9]+)\.p\.ngcs\.local', host.strip().lower())
    if not match:
        raise ValueError(f'cannot select an OTA server from ServiceHost={host!r}; supply --server')
    return f'http://ota{match[1]}.p.ngcs.local:9010'


def record_download_error(device, job, output):
    # Use the device clock, since event timestamps need not match the host.
    # These are events in the attempt's time window, not request-ID correlation.
    if 'fromDateTime' not in job:
        print('  no event boundary saved for this attempt', flush=True)
        return
    try:
        decoded = config_json(device, 'spool', 'CellularActivityEvents',
                              '--from-dt', job['fromDateTime'], '--format', 'json')
        event_file = output / (job['file'] + '.cellular.json')
        event_file.write_text(json.dumps(decoded, indent=2) + '\n', encoding='utf-8')
        job['cellularEventsFile'] = event_file.name
        job['httpStatuses'] = [field['raw'] for event in decoded['records']
                               if event['name'] == 'HttpResponseStatus'
                               for field in event['extraFields'] if field['name'] == 'http_status']
        job['networkEvents'] = [event['name'] for event in decoded['records']
                                if event['name'] in ('TcpConnectStarted', 'TcpConnected', 'TcpConnectFailed',
                                                     'TcpDisconnected', 'HttpResponseTimeout')]
        statuses = ', '.join(str(value) for value in job['httpStatuses']) or 'no status recorded'
        print(f"  HTTP: {statuses}; stored: {job['bytesStored']} bytes", flush=True)
        if job['networkEvents']:
            print('  Network: ' + ' -> '.join(job['networkEvents']), flush=True)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        job['cellularEventsError'] = str(exc)
        print(f'  could not read cellular events: {exc}', file=sys.stderr)


def service(device, *arguments):
    run_tool('as11_flash.py', device, 'service', *arguments)


def save_queue(path, queue):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(queue, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def load_queue(args):
    output, device = args.output, args.device
    path = output / 'downloads.json'
    if path.exists():
        queue = json.loads(path.read_text(encoding='utf-8'))
        if queue['device'] != device:
            raise ValueError('this output directory belongs to a different device selection')
    else:
        queue = {'device': device, 'jobs': []}
    if not args.urls and not args.server:
        # Recovery can start in bootloader service, where ServiceHost is not
        # readable. Reuse the server saved when this queue was generated.
        recovering = any(job['state'] in ('downloaded', 'dumped', 'extracted') for job in queue['jobs'])
        if (recovering or args.dry_run) and queue.get('server'):
            args.server = queue['server']
        elif args.dry_run:
            raise ValueError('--dry-run requires --server or a queue with a saved server')
        else:
            args.server = detect_server(device)
    jobs = requested_jobs(args)
    if args.server and not args.urls:
        queue['server'] = args.server
    previous = {job['url']: job for job in queue['jobs']}
    selected = []
    for request in jobs:
        job = previous.get(request['url'])
        if job is None:
            job = request
            if (output / job['file']).exists():
                raise ValueError(f"output already exists: {job['file']}")
            queue['jobs'].append(job)
        elif job['state'] in ('error', 'skipped', 'partial', 'cancelled'):
            attempt = job.get('attempt', 0)
            job.clear()
            job.update(request)
            job['attempt'] = attempt
        job['variant'] = request['variant']
        selected.append(job)
    return path, queue, selected


def wait_for_rpc(device, timeout, interval):
    deadline = time.monotonic() + timeout
    while True:
        try:
            status = rpc(device, 'get')
            if status['state'] != 'unavailable':
                return status
            last_error = 'AirbreakDownload is unavailable'
        except (subprocess.CalledProcessError, RuntimeError, KeyError, json.JSONDecodeError) as exc:
            last_error = str(exc)
        if time.monotonic() >= deadline:
            raise TimeoutError(f'application RPC did not become ready: {last_error}')
        time.sleep(interval)


def wait_for_download(device, timeout, interval):
    deadline = time.monotonic() + timeout
    previous = None
    while True:
        status = wait_for_rpc(device, deadline - time.monotonic(), interval)
        progress = (status['state'], status['bytesStored'])
        if progress != previous:
            print(f"  {progress[0]}: {progress[1]} bytes", flush=True)
            previous = progress
        if status['state'] in ('complete', 'error'):
            return status
        if status['state'] not in ('queued', 'downloading', 'unavailable'):
            raise RuntimeError(f"download left the local queue: {status['state']}")
        if time.monotonic() >= deadline:
            raise TimeoutError('download timeout; progress saved, rerun to continue waiting')
        time.sleep(interval)


def download_queue(args):
    output = args.output
    if not args.device.startswith(('can:', 'tcp:')):
        raise ValueError('-d requires a CAN adapter or TCP bridge')
    state_path, queue, jobs = load_queue(args)
    # The staging file is shared by every URL. Finish saving an earlier job
    # even when it was omitted from the new VID selection.
    unfinished = [job for job in queue['jobs'] if job['state'] in ('downloaded', 'dumped', 'extracted') or (job['state'] == 'downloading' and not args.force)]
    work = unfinished + [job for job in jobs if job not in unfinished]
    if args.dry_run:
        for job in work:
            print(f"{job['state']:12} {job['url']} -> {job['file']}")
        return 0
    output.mkdir(parents=True, exist_ok=True)
    save_queue(state_path, queue)

    def checkpoint(job, state):
        job['state'] = state
        save_queue(state_path, queue)

    for number, job in enumerate(work, 1):
        if job['state'] in ('done', 'error', 'skipped'):
            continue
        if job['state'] == 'pending' and any(other['variant'] == job['variant'] and other['state'] == 'done' for other in jobs):
            checkpoint(job, 'skipped')
            continue
        print(f"[{number}/{len(work)}] {job['url']}", flush=True)
        if job['state'] == 'pending' or (args.force and job['state'] == 'downloading'):
            if (output / job['file']).exists():
                raise ValueError(f"output already exists: {job['file']}")
            status = wait_for_rpc(args.device, args.boot_timeout, args.poll_interval)
            request = {'url': job['url']}
            joining = status['state'] == 'downloading' and not args.force
            if joining:
                encoded = config_json(args.device, 'get', 'CamlData')['result']['CamlData']
                config = json.loads(base64.b64decode(encoded))
                target = urlsplit(job['url'])
                path = target._replace(scheme='', netloc='').geturl()
                if (config['UPGRD_HTTPS'], config['UPGRD_HOST'].lower(), config['UPGRD_PORT'], config['UPGRD_PATH']) != (
                        target.scheme, target.hostname, str(target.port or 80), path):
                    raise RuntimeError('a different download is active; wait for it to finish')
            elif status['state'] == 'downloading':
                raise RuntimeError('download is active; wait for it to finish')
            elif args.force:
                request['force'] = True
            elif status['state'] not in ('idle', 'complete', 'error'):
                raise RuntimeError(f"upgrade path is occupied: {status['state']}; use --force to replace it")
            job['attempt'] = job.get('attempt', 0) + 1
            job['fromDateTime'] = config_json(args.device, 'gettime')['result']['dateTime']
            if not joining:
                rpc(args.device, 'set', request)
                if args.force:
                    for previous in queue['jobs']:
                        if previous['state'] == 'downloading':
                            previous['state'] = 'pending' if previous in jobs else 'cancelled'
            checkpoint(job, 'downloading')

        if job['state'] == 'downloading':
            retry = 0
            last_stored = 0
            while True:
                status = wait_for_download(args.device, args.download_timeout, args.poll_interval)
                if status['bytesStored'] > last_stored:
                    retry = 0
                    last_stored = status['bytesStored']
                if status['state'] != 'error' or not status.get('retryable') or retry >= args.retries:
                    break
                # The provider retains the URL and committed NOR offset. Set
                # the same URL to resume; older providers cannot do this.
                retry += 1
                print(f"  retry {retry}/{args.retries} from {status['bytesStored']} bytes in {args.retry_delay:g}s", flush=True)
                time.sleep(args.retry_delay)
                rpc(args.device, 'set', {'url': job['url']})
            job['bytesStored'] = status['bytesStored']
            job['size'] = status['size']
            if status['state'] == 'error':
                record_download_error(args.device, job, output)
                if not job['bytesStored']:
                    checkpoint(job, 'error')
                    continue
                job['incomplete'] = True
                name = Path(job['file'])
                job['artifactFile'] = f"{name.stem}.partial-{job.get('attempt', 1)}{name.suffix}"
            checkpoint(job, 'downloaded')

        # Each URL overwrites the one native staging file. Extract it before
        # returning to the application and submitting the next request.
        artifact = job.get('artifactFile', job['file'])
        nor_file = output / (artifact + '.nor.bin')
        if job['state'] == 'downloaded':
            service(args.device, 'enter')
            service(args.device, 'read-nor', str(nor_file), 'upgrade')
            checkpoint(job, 'dumped')
        if job['state'] == 'dumped':
            container = As11NorImage.from_file(nor_file).staged_upgrade().container
            if len(container) < job['bytesStored']:
                raise ValueError(f"staged OTA has {len(container)} bytes, expected {job['bytesStored']}")
            # AirbreakDownload reserves the maximum file size in NOR; only
            # bytesStored bytes belong to the downloaded response.
            container = container[:job['bytesStored']]
            destination = output / artifact
            temporary = destination.with_suffix('.part')
            temporary.write_bytes(container)
            temporary.replace(destination)
            checkpoint(job, 'extracted')

        if job['state'] == 'extracted':
            # On restart, the previous RESET may already have reached APPL.
            # ENTER handles either state, so retrying this phase is harmless.
            service(args.device, 'enter')
            service(args.device, 'reset')
            wait_for_rpc(args.device, args.boot_timeout, args.poll_interval)
            checkpoint(job, 'partial' if job.get('incomplete') else 'done')
            print(f"  saved {output / artifact}", flush=True)
            if job['state'] == 'partial':
                print('Partial download preserved; stopping before the next URL.', flush=True)
                return 1

    variants = {job['variant'] for job in jobs}
    done = {job['variant'] for job in jobs if job['state'] == 'done'}
    print(f"Downloaded: {len(done)}; unresolved: {len(variants - done)}")
    return 1 if variants - done else 0


def positive_seconds(text):
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError('must be positive')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('version', nargs='?', help='full target release, e.g. 17.8.6.0')
    parser.add_argument('--git', help='firmware git identifier (default: known value for this release)')
    parser.add_argument('--vids', type=int, nargs='+', help='variants to download; default: all catalogued variants')
    parser.add_argument('--package', action='append', help='FG package prefix; repeat to try several candidates')
    parser.add_argument('--server', help='HTTP server base URL (default: select otaNNN from device ServiceHost gsmNNN)')
    parser.add_argument('--urls', type=Path, help='use complete URLs from a text file instead of generating them')
    parser.add_argument('-d', '--device', required=True, help='CAN/TCP device for application RPC and bootloader service')
    parser.add_argument('-o', '--output', type=Path, required=True, help='output directory and persistent queue state')
    parser.add_argument('--poll-interval', type=positive_seconds, default=5, metavar='SECONDS')
    parser.add_argument('--download-timeout', type=positive_seconds, default=3600, metavar='SECONDS')
    parser.add_argument('--boot-timeout', type=positive_seconds, default=180, metavar='SECONDS')
    parser.add_argument('--retries', type=int, default=3, help='consecutive transport retries without download progress; 0 disables retries (default: 3)')
    parser.add_argument('--retry-delay', type=positive_seconds, default=30, metavar='SECONDS')
    parser.add_argument('--force', action='store_true', help='replace a queued download and start the requested file from zero; active downloads are rejected')
    parser.add_argument('--dry-run', action='store_true', help='show the queue without contacting a device or writing files')
    args = parser.parse_args(argv)
    if args.retries < 0:
        parser.error('--retries must be nonnegative')
    if args.urls and (args.version or args.git or args.vids or args.package):
        parser.error('--urls cannot be combined with version, --git, --vids or --package')
    return download_queue(args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\nInterrupted; rerun with the same arguments to resume.', file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError, RuntimeError, TimeoutError, subprocess.CalledProcessError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        sys.exit(1)
