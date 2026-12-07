"""Decide which experience fields need fetching and retain retry state in the sidecar."""
import time

from .i18n import tr


def number(value, default=0):
    return value if type(value) in (int, float) and 0 <= value < float('inf') else default


def visit_key(data):
    return data.get('latest_visit_id') or data.get('server_id') or ''


def requested_fields(settings, data, folder, now, *, refresh=True):
    if not settings.experience_enabled or not data.get('place_id'):
        return set()
    ttl = settings.experience_cache_hours * 3600
    saved_info = bool(data.get('name'))
    saved_cover = (folder / 'experience.png').is_file() if settings.api_cover else False
    info_age = now - number(data.get('info_fetched_at', data.get('fetched_at')))
    cover_age = now - number(data.get('cover_fetched_at', data.get('fetched_at')))
    enabled = set()
    if settings.api_info and (not saved_info or failure_for(data, 'info').get('manual') or (refresh and settings.auto_update_info and
            (not 0 <= info_age < ttl or data.get('language', '') != settings.experience_language))):
        enabled.add('info')
    if settings.api_cover and (not saved_cover or failure_for(data, 'cover').get('manual')
                               or (refresh and settings.auto_update_cover and not 0 <= cover_age < ttl)):
        enabled.add('cover')
    if not enabled and (settings.api_info or settings.api_cover) and not data.get('universe_id'):
        enabled.add('universe')
    return enabled


def failures(data):
    result = data.get('fetch_failures', {})
    return result if isinstance(result, dict) else {}


def failure_for(data, field):
    entry = failures(data).get(field)
    return entry if isinstance(entry, dict) else {}


def retry_state(settings, data, field, now, *, reset_allowed=True):
    entry = failure_for(data, field)
    count, due = int(number(entry.get('count'))), number(entry.get('due'))
    if reset_allowed and settings.experience_auto_retry:
        interval = {'hour': 3600, 'day': 86400}.get(settings.experience_retry_reset)
        if interval and now >= number(entry.get('at'), now) + interval:
            count, due = 0, number(entry.get('server_due'))
        if settings.experience_retry_reset == 'visit' and entry.get('visit') != visit_key(data):
            count, due = 0, number(entry.get('server_due'))
    # A reset opens a new budget. It still honors a previous Retry-After deadline.
    return count, due


def retry_allowed(settings, data, field, now, *, reset_allowed=True):
    count, due = retry_state(settings, data, field, now, reset_allowed=reset_allowed)
    return due <= now and (count == 0 or settings.experience_auto_retry and count <= settings.experience_retry_limit)


def save_outcomes(settings, data, outcomes, retry_after, *, reset_allowed, manual=False):
    state = dict(failures(data))
    now = time.time()
    for field, error in outcomes.items():
        if error:
            count, _ = retry_state(settings, data, field, now, reset_allowed=reset_allowed)
            state[field] = dict(count=count + 1, at=now, visit=visit_key(data), error=str(error), manual=manual,
                                due=now + max(settings.experience_retry_seconds, number(retry_after)),
                                server_due=now + number(retry_after))
        else:
            state.pop(field, None)
    data['fetch_failures'] = state
    reasons = (tr('{0}：{1}', tr(label), state[field]['error']) for field, label in
               (('info', '体验信息'), ('cover', '体验封面'), ('universe', 'Universe ID'))
               if isinstance(state.get(field), dict) and state[field].get('error'))
    data['error'] = '\n'.join(reasons)
    data['status'] = 'error' if data['error'] else 'ready'
