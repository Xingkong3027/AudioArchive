"""Rebuild contiguous Vorbis comment pages without shifting the file for each page."""
from io import BytesIO

from mutagen._tags import PaddingInfo
from mutagen.ogg import OggPage


def vorbis_candidates(raw, comments, vendor, recipes, cancelled):
    """Yield each reconstructed file. Callers authenticate bytes against the source hash."""
    stream = BytesIO(raw)
    try:
        page = OggPage(stream)
        while not page.packets or not page.packets[0].startswith(b'\x03vorbis'):
            page = OggPage(stream)
        pages = [page]
        while not (pages[-1].complete or len(pages[-1].packets) > 1):
            next_page = OggPage(stream)
            if next_page.serial != page.serial:
                return
            pages.append(next_page)
    except EOFError:
        return
    before, after = raw[:page.offset], raw[stream.tell():]
    packets = OggPage.to_packets(pages)
    old_size = len(packets[0])
    tails = {}
    comments.vendor = vendor
    normalized = []
    for values, requested in recipes:
        if cancelled():
            raise InterruptedError()
        list.clear(comments)
        comments.extend(values)
        comment = b'\x03vorbis' + comments.write()
        if requested == 0:
            normalized.append(comment)
        padding = (PaddingInfo(old_size - len(comment), len(raw) - old_size)._get_padding(None)
                   if requested is None else requested)
        packets[0] = comment + b'\0' * padding
        new = OggPage._from_packets_try_preserve(packets, pages)
        first, last = pages[0], pages[-1]
        for index, rebuilt in enumerate(new):
            rebuilt.sequence = first.sequence + index
            rebuilt.serial = first.serial
        new[0].first, new[0].last, new[0].continued = first.first, first.last, first.continued
        new[-1].first, new[-1].last, new[-1].complete = last.first, last.last, last.complete
        if not last.complete and len(new[-1].packets) == 1:
            new[-1].position = -1
        count = len(new)
        if count not in tails:
            if count == len(pages):
                tails[count] = after
            else:
                tail = BytesIO(after)
                OggPage.renumber(tail, first.serial, first.sequence + count)
                tails[count] = tail.getvalue()
        yield b''.join((before, *(p.write() for p in new), tails[count]))


    combined = combined_setup(stream, pages, packets, raw)
    if combined:
        setup, rest = combined
        for comment in normalized:
            if cancelled():
                raise InterruptedError()
            if sum(len(packet) // 255 + 1 for packet in (comment, setup)) > 255:
                continue
            header = OggPage()
            header.serial = page.serial
            header.sequence = page.sequence
            header.position = 0
            header.packets = [comment, setup]
            yield b''.join((before, header.write(), rest))


def combined_setup(stream, comment_pages, packets, raw):
    """Recover a single original header page when tag growth split off the setup."""
    page = comment_pages[0]
    if len(packets) == 2 and packets[1].startswith(b'\x05vorbis') and len(comment_pages) > 1:
        setup, consumed = packets[1], comment_pages
    elif len(packets) == 1:
        try:
            setup_page = OggPage(stream)
        except EOFError:
            return None
        if (setup_page.serial != page.serial or setup_page.continued or not setup_page.complete
                or len(setup_page.packets) != 1 or not setup_page.packets[0].startswith(b'\x05vorbis')):
            return None
        setup, consumed = setup_page.packets[0], comment_pages + [setup_page]
    else:
        return None
    if len(setup) // 255 + 2 > 255 or consumed[-1].last:
        return None
    tail = BytesIO(raw[consumed[-1].offset + consumed[-1].size:])
    OggPage.renumber(tail, page.serial, page.sequence + 1)
    return setup, tail.getvalue()
