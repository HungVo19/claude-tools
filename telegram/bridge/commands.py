"""Bot commands (/new, /continue, /resume, /sessions, /help). Stub until Task 15."""
from . import router


def handle(st, project, cfg, msg, api):
    router.reply(api, msg, router.NOT_YET)
