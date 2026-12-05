"""Short, bounded retries for transient storage errors; never ignore failures."""
import errno
import time

TRANSIENT={errno.EIO,errno.ESTALE,errno.ETIMEDOUT,errno.ECONNRESET,errno.ENOTCONN,errno.EHOSTUNREACH}

def retry(operation,check=lambda:None,notice=lambda attempt,delay,error:None,delays=(2,5,10)):
    for attempt in range(len(delays)+1):
        check()
        try:return operation()
        except OSError as error:
            if error.errno not in TRANSIENT or attempt==len(delays):raise
            delay=delays[attempt];notice(attempt+1,delay,error)
            deadline=time.monotonic()+delay
            while time.monotonic()<deadline:
                check();time.sleep(min(.2,max(0,deadline-time.monotonic())))
