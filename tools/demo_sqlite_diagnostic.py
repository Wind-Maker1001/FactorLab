"""Optional service-local SQLite diagnostic bridge to the existing journal socket."""
import os
import selectors
import signal
import socket
import subprocess
import sys


def main():
    command = sys.argv[1:]
    if command[:1] == ['--']:
        command = command[1:]
    if os.environ.get('FACTORLAB_SQLITE_DIAGNOSTIC_ENABLE') != '1':
        os.execvp(command[0], command)
    receiver, sender = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    receiver.setblocking(False)
    journal = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    address = os.environ.get('FACTORLAB_SQLITE_DIAGNOSTIC_JOURNAL', '/run/systemd/journal/socket')
    env = dict(os.environ, FACTORLAB_SQLITE_DIAGNOSTIC_FD=str(sender.fileno()))
    child = subprocess.Popen(command, env=env, pass_fds=(sender.fileno(),))
    sender.close()
    def forward(signum, _frame):
        child.send_signal(signum)
    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    pidfd = os.pidfd_open(child.pid)
    selector = selectors.DefaultSelector()
    selector.register(pidfd, selectors.EVENT_READ, 'exit')
    selector.register(receiver, selectors.EVENT_READ, 'data')
    def deliver():
        # Fixed per-wakeup work budget; neither endpoint waits for journal capacity.
        for _ in range(64):
            try:
                payload = receiver.recv(4096)
            except BlockingIOError:
                break
            try:
                journal.sendto(b'PRIORITY=3\nSYSLOG_IDENTIFIER=factorlab-sqlite\nMESSAGE=' + payload + b'\n',
                               socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL, address)
            except OSError:
                pass
    try:
        while True:
            events = selector.select()
            deliver()
            if any(key.data == 'exit' for key, _ in events):
                code = child.wait()
                if code < 0:
                    signal.signal(-code, signal.SIG_DFL)
                    os.kill(os.getpid(), -code)
                return code
    finally:
        selector.close()
        os.close(pidfd)
        receiver.close()
        journal.close()


if __name__ == '__main__':
    sys.exit(main())
