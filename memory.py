"""Local, scoped memory and explicitly reviewed experience for Aureiya.

No network calls. Owner reviews are evidence annotations, not model training or
independent verification. Shared lessons expose only the approved method.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import re
import sqlite3
import uuid

AGENTS = frozenset({'empress', 'elder', 'younger'})
KINDS = frozenset({'fact', 'preference', 'archive'})
MAX_RECORD = 12000


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _id():
    return uuid.uuid4().hex


def _agent(agent):
    if not isinstance(agent, str) or agent not in AGENTS:
        raise ValueError('Неизвестный агент')
    return agent


def _object(data):
    if not isinstance(data, dict):
        raise ValueError('Ожидается объект')
    return data


def _text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{label}: требуется текст до {limit} символов')
    return value.strip()


def _terms(text):
    return re.findall(r'[^\W_]+', text.casefold().replace('ё', 'е'), flags=re.UNICODE)


def _score(query, candidate):
    """Bounded lexical match with simple prefix support, not semantic search."""
    q = _terms(query)[:32]
    h = _terms(candidate)
    if not q:
        return 0
    hs = set(h)
    score = 0
    for token in set(q):
        if token in hs:
            score += 4
        elif len(token) >= 5 and any(len(w) >= 5 and (w.startswith(token) or token.startswith(w)) for w in hs):
            score += 1
    phrase = ' '.join(q)
    return score + (6 if score and phrase in ' '.join(h) else 0)


class Memory:
    def __init__(self, path):
        self.path = str(path)
        with self.db() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS aureiya_memory_records(
                    id TEXT PRIMARY KEY, agent TEXT NOT NULL, kind TEXT NOT NULL,
                    title TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1, request_id TEXT,
                    UNIQUE(agent, request_id)
                );
                CREATE TABLE IF NOT EXISTS aureiya_memory_lessons(
                    id TEXT PRIMARY KEY, agent TEXT NOT NULL, source_id TEXT NOT NULL,
                    method TEXT NOT NULL, outcome TEXT NOT NULL, rating INTEGER NOT NULL,
                    created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY(source_id) REFERENCES aureiya_memory_records(id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS aureiya_memory_current_review
                    ON aureiya_memory_lessons(agent,source_id) WHERE active=1;
                CREATE TABLE IF NOT EXISTS aureiya_memory_shares(
                    lesson_id TEXT NOT NULL, recipient TEXT NOT NULL,
                    created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY(lesson_id,recipient),
                    FOREIGN KEY(lesson_id) REFERENCES aureiya_memory_lessons(id)
                );
                CREATE INDEX IF NOT EXISTS aureiya_memory_owner_index
                    ON aureiya_memory_records(agent,active,created_at);
            ''')

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as c:
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA foreign_keys=ON')
            with c:
                yield c

    @staticmethod
    def _record(row):
        d = dict(row)
        d['active'] = bool(d['active'])
        d['provenance'] = 'completed_request' if d['kind'] == 'result' else 'owner'
        return d

    @staticmethod
    def _lesson(c, row, own=True):
        d = dict(row)
        d['active'] = bool(d['active'])
        d['verification'] = 'owner_review'
        if own:
            d['recipients'] = [r[0] for r in c.execute('''SELECT recipient FROM aureiya_memory_shares
                WHERE lesson_id=? AND active=1 ORDER BY recipient''', (d['id'],))]
        else:
            # Never include the private source ID, record body, or other destinations.
            d.pop('source_id', None)
        return d

    def _own_record(self, c, agent, record_id):
        row = c.execute('SELECT * FROM aureiya_memory_records WHERE id=? AND agent=? AND active=1', (record_id, agent)).fetchone()
        if row is None:
            raise ValueError('Активная личная запись не найдена')
        return row

    def _own_lesson(self, c, agent, lesson_id):
        row = c.execute('''SELECT l.*,r.kind AS source_kind FROM aureiya_memory_lessons l
            JOIN aureiya_memory_records r ON l.source_id=r.id AND r.agent=l.agent
            WHERE l.id=? AND l.agent=? AND l.active=1 AND r.active=1''', (lesson_id, agent)).fetchone()
        if row is None:
            raise ValueError('Активный личный урок не найден')
        return row

    def add(self, agent, data):
        agent = _agent(agent)
        data = _object(data)
        kind = data.get('kind')
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError('Тип записи: факт, предпочтение или архив')
        title = _text(data.get('title'), 'Название', 200)
        body = _text(data.get('text'), 'Запись', MAX_RECORD)
        rid = _id()
        with self.db() as c:
            c.execute('''INSERT INTO aureiya_memory_records(id,agent,kind,title,text,created_at)
                VALUES(?,?,?,?,?,?)''', (rid, agent, kind, title, body, _now()))
            return self._record(self._own_record(c, agent, rid))

    def record_result(self, agent, request_id, question, answer):
        """Trusted integration only: call after an actual persisted successful response.

        Not an externally writable request API. This record remains private and may
        be revoked. Repeat of the same request is idempotent; different content fails.
        """
        agent = _agent(agent)
        request_id = _text(request_id, 'Идентификатор ответа', 200)
        question = _text(question, 'Вопрос', MAX_RECORD)
        answer = _text(answer, 'Ответ', MAX_RECORD)
        title = question[:200]
        body = 'Вопрос:\n' + question + '\n\nОтвет:\n' + answer
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            old = c.execute('SELECT * FROM aureiya_memory_records WHERE agent=? AND request_id=?', (agent, request_id)).fetchone()
            if old:
                if old['text'] != body or old['title'] != title:
                    raise ValueError('Содержимое сохранённого ответа отличается')
                return self._record(old)
            rid = _id()
            c.execute('''INSERT INTO aureiya_memory_records(id,agent,kind,title,text,created_at,request_id)
                VALUES(?,?,?,?,?,?,?)''', (rid, agent, 'result', title, body, _now(), request_id))
            return self._record(self._own_record(c, agent, rid))

    def review(self, agent, data):
        agent = _agent(agent)
        data = _object(data)
        source_id = _text(data.get('source_id'), 'Источник', 200)
        method = _text(data.get('method'), 'Урок', 1500)
        outcome = data.get('outcome')
        rating = data.get('rating')
        if outcome not in ('helped', 'failed') or type(rating) is not int or not 1 <= rating <= 5:
            raise ValueError('Нужны результат (helped/failed) и оценка 1–5')
        if (outcome == 'helped' and rating < 4) or (outcome == 'failed' and rating > 3):
            raise ValueError('Оценка противоречит результату: помогло 4–5, не помогло 1–3')
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            src = self._own_record(c, agent, source_id)
            if src['kind'] not in ('archive','result'):
                raise ValueError('Урок должен опираться на запись результата или архив с описанием опыта')
            old = c.execute('SELECT * FROM aureiya_memory_lessons WHERE agent=? AND source_id=? AND active=1', (agent, source_id)).fetchone()
            if old and (old['method'], old['outcome'], old['rating']) == (method, outcome, rating):
                return self._lesson(c, self._own_lesson(c, agent, old['id']))
            if old:
                self._retire_lesson(c, old['id'])
            lid = _id()
            c.execute('''INSERT INTO aureiya_memory_lessons(id,agent,source_id,method,outcome,rating,created_at)
                VALUES(?,?,?,?,?,?,?)''', (lid, agent, source_id, method, outcome, rating, _now()))
            return self._lesson(c, self._own_lesson(c, agent, lid))

    @staticmethod
    def _retire_lesson(c, lid):
        c.execute('UPDATE aureiya_memory_lessons SET active=0 WHERE id=?', (lid,))
        c.execute('UPDATE aureiya_memory_shares SET active=0 WHERE lesson_id=?', (lid,))

    def share(self, agent, data):
        agent = _agent(agent)
        data = _object(data)
        lid = _text(data.get('id'), 'Урок', 200)
        recipients = data.get('recipients')
        if not isinstance(recipients, list) or not recipients or len(recipients) > 2:
            raise ValueError('Выберите одного или двух получателей')
        for r in recipients:
            _agent(r)
            if r == agent:
                raise ValueError('Нельзя поделиться уроком с собой')
        recipients = sorted(set(recipients))
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            lesson = self._own_lesson(c, agent, lid)
            if lesson['outcome'] != 'helped' or lesson['rating'] < 4:
                raise ValueError('Можно передать только подтверждённый полезный способ')
            c.execute('UPDATE aureiya_memory_shares SET active=0 WHERE lesson_id=?', (lid,))
            for r in recipients:
                c.execute('''INSERT INTO aureiya_memory_shares(lesson_id,recipient,created_at,active)
                    VALUES(?,?,?,1) ON CONFLICT(lesson_id,recipient) DO UPDATE SET active=1,created_at=excluded.created_at''', (lid,r,_now()))
            return self._lesson(c, lesson)

    def revoke(self, agent, data):
        agent = _agent(agent)
        data = _object(data)
        ident = _text(data.get('id'), 'Идентификатор', 200)
        kind = data.get('kind')
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            if kind == 'record':
                row = c.execute('SELECT id FROM aureiya_memory_records WHERE id=? AND agent=?', (ident, agent)).fetchone()
                if row is None:
                    raise ValueError('Личная запись не найдена')
                c.execute('UPDATE aureiya_memory_records SET active=0 WHERE id=?', (ident,))
                for r in c.execute('SELECT id FROM aureiya_memory_lessons WHERE source_id=? AND agent=?', (ident, agent)).fetchall():
                    self._retire_lesson(c, r[0])
            elif kind in ('lesson', 'share'):
                row = c.execute('SELECT id FROM aureiya_memory_lessons WHERE id=? AND agent=?', (ident, agent)).fetchone()
                if row is None:
                    raise ValueError('Личный урок не найден')
                if kind == 'lesson':
                    self._retire_lesson(c, ident)
                else:
                    c.execute('UPDATE aureiya_memory_shares SET active=0 WHERE lesson_id=?', (ident,))
            else:
                raise ValueError('Тип отзыва: record, lesson или share')
        return {'ok': True, 'id': ident, 'kind': kind}

    def state(self, agent):
        agent = _agent(agent)
        with self.db() as c:
            records = [self._record(r) for r in c.execute('''SELECT * FROM aureiya_memory_records
                WHERE agent=? AND active=1 ORDER BY created_at DESC,rowid DESC''', (agent,))]
            lessons = [self._lesson(c,r) for r in c.execute('''SELECT l.*,r.kind AS source_kind FROM aureiya_memory_lessons l
                JOIN aureiya_memory_records r ON l.source_id=r.id AND r.agent=l.agent
                WHERE l.agent=? AND l.active=1 AND r.active=1 ORDER BY l.created_at DESC,l.rowid DESC''', (agent,))]
            shared = [self._lesson(c,r,False) for r in c.execute('''SELECT l.*,r.kind AS source_kind FROM aureiya_memory_shares s
                JOIN aureiya_memory_lessons l ON l.id=s.lesson_id JOIN aureiya_memory_records r ON r.id=l.source_id AND r.agent=l.agent
                WHERE s.recipient=? AND s.active=1 AND l.active=1 AND r.active=1 AND l.outcome='helped' AND l.rating>=4
                ORDER BY s.created_at DESC,l.id''', (agent,))]
        metrics = {'records': len(records), 'facts': sum(r['kind']=='fact' for r in records),
                   'preferences': sum(r['kind']=='preference' for r in records),
                   'archive': sum(r['kind']=='archive' for r in records),
                   'completed_results': sum(r['kind']=='result' for r in records),
                   'reviewed': len(lessons), 'helped': sum(l['outcome']=='helped' for l in lessons),
                   'failed': sum(l['outcome']=='failed' for l in lessons),
                   'reviewed_completed_results': sum(l['source_kind']=='result' for l in lessons),
                   'received_lessons': len(shared),
                   'mean_rating': round(sum(l['rating'] for l in lessons)/len(lessons),2) if lessons else None}
        return {'records':records,'lessons':lessons,'shared':shared,'metrics':metrics}

    def search(self, agent, query):
        agent = _agent(agent)
        query = _text(query, 'Поиск', 500)
        state = self.state(agent)
        ranked = []
        for r in state['records']:
            s = _score(query, r['title'] + ' ' + r['text'])
            if s:
                ranked.append((s, {'type':'record', **r}))
        for l in state['lessons'] + state['shared']:
            s = _score(query, l['method'])
            if s:
                ranked.append((s, {'type':'lesson', 'shared':l['agent']!=agent, **l}))
        ranked.sort(key=lambda t:(t[0],t[1]['created_at'],t[1]['id']),reverse=True)
        return {'query':query,'matches':[dict(r, score=s) for s,r in ranked[:30]],'method':'lexical'}
