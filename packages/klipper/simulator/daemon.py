#!/usr/bin/env python3
import argparse
import errno
import os
from pathlib import Path
import pty
import selectors
import signal
import sys
import time
import tty

from protocol import McuProtocol, UnsupportedCommand


class PtyDaemon:
    def __init__(self, board, dictionary, path):
        self.board = board
        self.path = Path(path)
        self.protocol = McuProtocol(dictionary)
        self.stop = False
        self.master = None
        self.slave_name = None

    def request_stop(self, signum, frame):
        self.stop = True

    def write_all(self, data):
        assert self.master is not None
        view = memoryview(data)
        while view and not self.stop:
            try:
                count = os.write(self.master, view)
                view = view[count:]
            except BlockingIOError:
                time.sleep(0.001)
            except OSError as error:
                if error.errno in (errno.EIO, errno.EPIPE):
                    return
                raise

    def run(self):
        if os.path.lexists(self.path):
            raise RuntimeError(f'refusing to replace existing path: {self.path}')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.master, slave = pty.openpty()
        tty.setraw(slave)
        os.set_blocking(self.master, False)
        self.slave_name = os.ttyname(slave)
        os.symlink(self.slave_name, self.path)
        os.chmod(self.slave_name, 0o660)
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)
        print(f'{self.board}: {self.path} -> {self.slave_name}', flush=True)
        selector = selectors.DefaultSelector()
        selector.register(self.master, selectors.EVENT_READ)
        # Without a reader, writes should return EIO rather than fill a held slave.
        os.close(slave)
        try:
            while not self.stop:
                for key, mask in selector.select(0.1):
                    try:
                        data = os.read(self.master, 4096)
                    except OSError as error:
                        if error.errno == errno.EIO:
                            time.sleep(0.05)
                            continue
                        if error.errno == errno.EAGAIN:
                            continue
                        raise
                    if not data:
                        continue
                    try:
                        self.write_all(self.protocol.feed(data))
                    except UnsupportedCommand as error:
                        print(f'{self.board}: unsupported command: {error}',
                              file=sys.stderr, flush=True)
                self.write_all(self.protocol.telemetry())
        finally:
            selector.close()
            os.close(self.master)
            if (self.path.is_symlink()
                    and os.readlink(self.path) == self.slave_name):
                self.path.unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--board', required=True)
    parser.add_argument('--dictionary', required=True)
    parser.add_argument('--path', required=True)
    args = parser.parse_args()
    PtyDaemon(args.board, args.dictionary, args.path).run()


if __name__ == '__main__':
    main()
