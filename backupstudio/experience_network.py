"""Public Roblox API client. Requests carry immutable session tokens, never a live folder."""
from .i18n import tr
from collections import OrderedDict, deque
import json
import time
from urllib.parse import urlencode, urlparse
from PySide6.QtCore import QObject, Signal, QUrl, QTimer
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply, QNetworkProxyFactory, QNetworkProxy
from .experience_cache import ExperienceCache


class ExperienceClient(QObject):
    completed = Signal(object)

    def __init__(self, parent=None, cache_folder=None, cache_hours=24):
        super().__init__(parent)
        QNetworkProxyFactory.setUseSystemConfiguration(True)
        self.manager = QNetworkAccessManager(self)
        self.queue = deque()
        self.active = {}
        self.replies = set()
        self.cache = OrderedDict()
        self.disk_cache = ExperienceCache(cache_folder, cache_hours)
        self.groups = {}
        self.cooldowns = {}
        self.epoch = 0

    def configure_proxy(self, settings):
        kind = QNetworkProxy.ProxyType
        if settings.proxy_mode == 'system':
            self.manager.setProxy(QNetworkProxy(kind.DefaultProxy))
        elif settings.proxy_mode == 'none':
            self.manager.setProxy(QNetworkProxy(kind.NoProxy))
        else:
            proxy_type = kind.Socks5Proxy if settings.proxy_type == 'socks5' else kind.HttpProxy
            self.manager.setProxy(QNetworkProxy(proxy_type, settings.proxy_host.strip(), settings.proxy_port,
                                               settings.proxy_user, settings.proxy_password))

    def cancel(self):
        self.epoch += 1
        self.queue.clear()
        self.active.clear()
        self.groups.clear()
        for reply in list(self.replies):
            reply.abort()

    def offer(self, jobs):
        for job in jobs:
            if len(self.queue) >= 128:
                self.completed.emit({"job": job, "error": tr('待获取的体验较多，稍后重试'), "retry_after": 30})
            else:
                self.queue.append(dict(job))
        self.pump()

    def pump(self):
        while self.queue and len(self.active) < 2:
            job = self.queue.popleft()
            context = {"job": job, "epoch": self.epoch, "retry_after": 0}
            self.active[job["token"]] = context
            self.start(context)

    def finish(self, context, **result):
        job = context["job"]
        if context["epoch"] != self.epoch or self.active.pop(job["token"], None) is None:
            return
        payload = {"retry_after": context["retry_after"], "resolved_universe": context.get("universe", ""),
                   "info": context.get("info", {}), "fetched_at": context.get("fetched_at", 0),
                   "cache_hit": context.get("cache_hit", False), **result}
        payload.update(info_fetched_at=context.get('info_fetched_at', 0), cover_fetched_at=context.get('cover_fetched_at', 0))
        if result.get('error') and context.get('universe'):
            stale = self.disk_cache.get_info(context['universe'], job['language'], allow_expired=True)
            cover = self.disk_cache.get_cover(context['universe'], allow_expired=True, language=job['language'])
            if stale and job.get('api_info', True):
                payload.update(fallback_info=stale['info'], fetched_at=stale['fetched_at'], cache_hit=True)
            if cover and job.get('api_cover', True):
                payload['fallback_image'] = cover['image']
        self.completed.emit({"job": job, **payload})
        group = context.get('group')
        if group and self.groups.get(group, (None,))[0] is context:
            _, followers = self.groups.pop(group)
            for follower in followers:
                if self.active.pop(follower['job']['token'], None) is not None:
                    self.completed.emit({'job': follower['job'], **payload})
        QTimer.singleShot(0, self.pump)

    def get(self, context, url, callback, binary=False, on_error=None):
        if context["epoch"] != self.epoch:
            return
        host = urlparse(url).hostname
        remaining = self.cooldowns.get(host, 0) - time.monotonic()
        if remaining > 0:
            context['retry_after'] = max(context['retry_after'], remaining)
            error = tr('Roblox 请求暂时受限，等待后重试')
            on_error(error) if on_error else self.finish(context, error=error)
            return
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(8000)
        language = context["job"]["language"]
        if language:
            request.setRawHeader(b"Accept-Language", language.encode("ascii"))
        request.setAttribute(QNetworkRequest.Attribute.CookieLoadControlAttribute, QNetworkRequest.LoadControl.Manual)
        request.setAttribute(QNetworkRequest.Attribute.CookieSaveControlAttribute, QNetworkRequest.LoadControl.Manual)
        reply = self.manager.get(request)
        self.replies.add(reply)
        # A total deadline also covers a server that trickles bytes indefinitely.
        deadline = QTimer(reply)
        deadline.setSingleShot(True)
        abort_reason = ''
        def abort(reason):
            nonlocal abort_reason
            abort_reason = reason
            reply.abort()
        deadline.timeout.connect(lambda: abort(tr('等待 Roblox API 响应超时')))
        deadline.start(15000)
        reply.downloadProgress.connect(lambda received, total: abort(tr('响应过大')) if max(received, total) > 8 * 1024 * 1024 else None)

        def done():
            deadline.stop()
            self.replies.discard(reply)
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            error = abort_reason or (reply.errorString() if reply.error() != QNetworkReply.NetworkError.NoError else "")
            if error:
                try:
                    detail = json.loads(bytes(reply.read(4096))).get('errors', [{}])[0].get('message', '')
                    if detail:
                        error += ': ' + str(detail)[:300]
                except (ValueError, TypeError, AttributeError, IndexError):
                    pass
                if isinstance(status, int) and status >= 400:
                    error = tr('HTTP {0}：{1}', status, error)
            value = None
            try:
                delay = bytes(reply.rawHeader("Retry-After")).decode("ascii")
                if delay.isdigit():
                    context["retry_after"] = max(context["retry_after"], min(86400, int(delay)))
                else:
                    from email.utils import parsedate_to_datetime
                    context["retry_after"] = max(context["retry_after"], min(86400, max(0, parsedate_to_datetime(delay).timestamp() - time.time())))
            except (ValueError, TypeError, UnicodeError, OverflowError):
                pass
            if status == 429:
                context['retry_after'] = max(context['retry_after'], 30)
                self.cooldowns[host] = time.monotonic() + context['retry_after']
            if not error:
                try:
                    raw = bytes(reply.readAll())
                    if len(raw) > 8 * 1024 * 1024:
                        raise ValueError(tr('响应过大'))
                    value = raw if binary else json.loads(raw)
                except (ValueError, UnicodeError) as exc:
                    error = tr('服务器数据无法解析：{0}', exc)
            reply.deleteLater()
            if context["epoch"] == self.epoch:
                if error:
                    on_error(error) if on_error else self.finish(context, error=error)
                else:
                    try:
                        callback(value)
                    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                        on_error(str(exc)) if on_error else self.finish(context, error=str(exc))
        reply.finished.connect(done)

    @staticmethod
    def matching(data, field, expected):
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            for item in data["data"]:
                if isinstance(item, dict) and str(item.get(field)) == str(expected):
                    return item
        raise ValueError(tr('Roblox 未返回对应体验的数据，可能未公开或暂不可用'))

    def start(self, context):
        job = context["job"]
        place, universe = job["place_id"], job.get("universe_id", "")
        resolve_only = job.get('resolve_only', False)
        if not resolve_only and not job.get('api_info', True) and not job.get('api_cover', True):
            self.finish(context, info={}, image=b'', disabled=True)
            return
        if (not str(place).isdigit() and not universe) or (universe and not str(universe).isdigit()):
            self.finish(context, error=tr('体验 ID 无效'))
            return
        if not universe and not job.get('force_refresh'):
            universe = self.disk_cache.get_place(place)
        def found(universe):
            if resolve_only:
                context['universe'] = str(universe)
                self.finish(context)
            else:
                self.details(context, str(universe))

        if universe:
            self.disk_cache.put_place(place, universe) if job.get('universe_id') else None
            found(universe)
        else:
            def resolved(data):
                universe = str(data.get("universeId", "")) if isinstance(data, dict) else ""
                if not universe.isdigit() or int(universe) < 1:
                    raise ValueError(tr('暂时无法根据 Place ID 获取 Universe ID'))
                self.disk_cache.put_place(place, universe)
                found(universe)
            self.get(context, f"https://apis.roblox.com/universes/v1/places/{place}/universe", resolved)

    def details(self, context, universe):
        context['universe'] = universe
        job = context['job']
        info_on, cover_on = job.get('api_info', True), job.get('api_cover', True)
        group = (universe, job['language'], info_on, cover_on, bool(job.get('force_refresh')))
        if group in self.groups:
            self.groups[group][1].append(context)
            return
        context['group'] = group
        self.groups[group] = context, []
        cached_info = None if job.get('force_refresh') else self.disk_cache.get_info(universe, job['language'])
        cached_cover = None if job.get('force_refresh') else self.disk_cache.get_cover(universe, language=job['language'])
        if cached_cover:
            try:
                from .experience import image_assets
                image_assets(cached_cover['image'])
            except ValueError:
                cached_cover = None
        state = dict(info={}, image=b'', details_error='', cover_error='', used_network=False)

        def finish():
            errors = [state[k] for k in ('details_error', 'cover_error') if state[k]]
            self.finish(context, info=state['info'], image=state['image'],
                        details_error=state['details_error'], cover_error=state['cover_error'],
                        error='; '.join(errors), cache_hit=not state['used_network'],
                        fetched_at=context.get('info_fetched_at') or context.get('cover_fetched_at') or 0)

        def cover_error(error):
            state['cover_error'] = error
            finish()

        def fetch_cover():
            if not cover_on:
                finish(); return
            if cached_cover:
                state['image'] = cached_cover['image']
                context['cover_fetched_at'] = cached_cover['fetched_at']
                finish(); return
            state['used_network'] = True
            def got_icon(data):
                icon = self.matching(data, 'targetId', universe)
                if icon.get('state') != 'Completed':
                    raise ValueError(tr('方形封面暂不可用（{0}）', icon.get('state', 'Unknown')))
                url = str(icon.get('imageUrl', ''))
                parsed = urlparse(url)
                host = parsed.hostname or ''
                if parsed.scheme != 'https' or not any(host == domain or host.endswith('.' + domain) for domain in ('rbxcdn.com', 'roblox.com')):
                    raise ValueError(tr('封面地址不属于 Roblox 图片服务'))
                def got_image(raw):
                    from .experience import image_assets
                    image_assets(raw)
                    saved = self.disk_cache.put_cover(universe, raw)
                    state['image'] = raw
                    context['cover_fetched_at'] = saved['fetched_at']
                    finish()
                self.get(context, url, got_image, binary=True, on_error=cover_error)
            self.get(context, 'https://thumbnails.roblox.com/v1/games/icons?' + urlencode({
                'universeIds': universe, 'size': '512x512', 'format': 'Png', 'isCircular': 'false'}), got_icon, on_error=cover_error)

        def info_error(error):
            state['details_error'] = error
            fetch_cover()

        if not info_on:
            fetch_cover(); return
        if cached_info:
            state['info'] = cached_info['info']
            context['info_fetched_at'] = cached_info['fetched_at']
            fetch_cover(); return
        state['used_network'] = True
        def got_info(data):
            item = self.matching(data, 'id', universe)
            if not isinstance(item.get('name'), str) or not item['name'].strip():
                raise ValueError(tr('体验名称为空'))
            info = dict(universe_id=universe, name=item['name'], description=str(item.get('description') or ''),
                        creator=str(item.get('creator', {}).get('name', '')), root_place_id=str(item.get('rootPlaceId') or ''),
                        icon_api='games/icons')
            saved = self.disk_cache.put_info(universe, job['language'], info)
            state['info'] = context['info'] = info
            context['info_fetched_at'] = saved['fetched_at']
            fetch_cover()
        self.get(context, 'https://games.roblox.com/v1/games?' + urlencode({'universeIds': universe}), got_info, on_error=info_error)
