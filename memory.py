"""Local, scoped memory and explicitly reviewed experience for Aureiya.

No network calls. Owner reviews are evidence annotations, not model training or
independent verification. Shared lessons expose only the approved method.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import re
import sqlite3
import uuid
from functools import lru_cache

AGENTS = frozenset({'empress', 'elder', 'younger', 'attendant'})
KINDS = frozenset({'fact', 'preference', 'archive'})
MAX_RECORD = 12000
CATEGORIES = frozenset({'all', 'fact', 'preference', 'archive', 'result', 'lessons', 'shared'})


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


def _fold(text):
    return text.casefold().replace('ё', 'е')


@lru_cache(maxsize=64)
def _browse_terms(query):
    return tuple(dict.fromkeys(_terms(query))) or (_fold(query),)


def _contains(query, candidate):
    folded = _fold(candidate)
    return all(token in folded for token in _browse_terms(query))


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
                CREATE INDEX IF NOT EXISTS aureiya_memory_record_browse
                    ON aureiya_memory_records(agent,active,kind,created_at);
                CREATE INDEX IF NOT EXISTS aureiya_memory_lesson_browse
                    ON aureiya_memory_lessons(agent,active,created_at);
                CREATE INDEX IF NOT EXISTS aureiya_memory_share_browse
                    ON aureiya_memory_shares(recipient,active,created_at);
            ''')

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as c:
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA foreign_keys=ON')
            c.create_function('aureiya_contains', 2, _contains, deterministic=True)
            c.create_function('aureiya_score', 2, _score, deterministic=True)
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
        if not isinstance(recipients, list) or not recipients or len(recipients) > len(AGENTS) - 1:
            raise ValueError('Выберите от одного до трёх получателей')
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

    @staticmethod
    def _summary(c, agent):
        """SQL counts only: never load source text or lesson bodies."""
        counts = {k: 0 for k in CATEGORIES}
        for r in c.execute("""SELECT kind, COUNT(*) AS n FROM aureiya_memory_records
            WHERE agent=? AND active=1 GROUP BY kind""", (agent,)):
            if r['kind'] in KINDS or r['kind'] == 'result':
                counts[r['kind']] = r['n']
        l = c.execute("""SELECT COUNT(*) AS reviewed,
            COALESCE(SUM(l.outcome='helped'),0) AS helped,
            COALESCE(SUM(l.outcome='failed'),0) AS failed,
            COALESCE(SUM(r.kind='result'),0) AS reviewed_completed_results,
            SUM(l.rating) AS ratings
            FROM aureiya_memory_lessons l JOIN aureiya_memory_records r
            ON r.id=l.source_id AND r.agent=l.agent
            WHERE l.agent=? AND l.active=1 AND r.active=1""", (agent,)).fetchone()
        shared = c.execute("""SELECT COUNT(*) FROM aureiya_memory_shares s
            JOIN aureiya_memory_lessons l ON l.id=s.lesson_id
            JOIN aureiya_memory_records r ON r.id=l.source_id AND r.agent=l.agent
            WHERE s.recipient=? AND s.active=1 AND l.active=1 AND r.active=1
              AND l.outcome='helped' AND l.rating>=4""", (agent,)).fetchone()[0]
        records = sum(counts[k] for k in (*KINDS, 'result'))
        counts.update(lessons=l['reviewed'], shared=shared, all=records+l['reviewed']+shared)
        metrics = {'records':records, 'facts':counts['fact'], 'preferences':counts['preference'],
                   'archive':counts['archive'], 'completed_results':counts['result'],
                   'reviewed':l['reviewed'], 'helped':l['helped'], 'failed':l['failed'],
                   'reviewed_completed_results':l['reviewed_completed_results'], 'received_lessons':shared,
                   'mean_rating':round(l['ratings']/l['reviewed'],2) if l['reviewed'] else None}
        return {'metrics':metrics,'counts':counts}

    def summary(self, agent):
        agent = _agent(agent)
        with self.db() as c:
            c.execute('BEGIN')
            return self._summary(c, agent)

    @staticmethod
    def _branches(agent, category, query='', score=False, count=False):
        """Compose parameterized, scope-first SQL; never expose private shared source text.

        Browse matches case-insensitive substrings of all query terms. Legacy
        search() keeps its ranked lexical matching. No SQL wildcard interpolation.
        """
        statements, params = [], []
        parts = []
        if category in KINDS or category in ('all','result'):
            parts.append(('record', 'r',
                'FROM aureiya_memory_records r WHERE r.agent=? AND r.active=1' +
                (' AND r.kind=?' if category != 'all' else ''),
                [agent] + ([category] if category != 'all' else []),
                "r.title||' '||r.text", "r.id,r.agent,r.kind,r.title,r.created_at,r.created_at AS sort_at,r.rowid AS ordinal,'record' AS type,0 AS shared,NULL AS source_id,NULL AS source_kind,NULL AS outcome,NULL AS rating"))
        if category in ('all','lessons'):
            parts.append(('lesson','l',
                'FROM aureiya_memory_lessons l JOIN aureiya_memory_records r ON r.id=l.source_id AND r.agent=l.agent WHERE l.agent=? AND l.active=1 AND r.active=1',
                [agent],'l.method',
                "l.id,l.agent,'lesson' AS kind,CASE l.outcome WHEN 'helped' THEN 'Полезный урок' ELSE 'Неудачный опыт' END AS title,l.created_at,l.created_at AS sort_at,l.rowid AS ordinal,'lesson' AS type,0 AS shared,l.source_id,r.kind AS source_kind,l.outcome,l.rating"))
        if category in ('all','shared'):
            parts.append(('lesson','l',
                "FROM aureiya_memory_shares s JOIN aureiya_memory_lessons l ON l.id=s.lesson_id JOIN aureiya_memory_records r ON r.id=l.source_id AND r.agent=l.agent WHERE s.recipient=? AND s.active=1 AND l.active=1 AND r.active=1 AND l.outcome='helped' AND l.rating>=4",
                [agent],'l.method',
                "l.id,l.agent,'lesson' AS kind,'Общий урок' AS title,l.created_at,s.created_at AS sort_at,s.rowid AS ordinal,'lesson' AS type,1 AS shared,NULL AS source_id,r.kind AS source_kind,l.outcome,l.rating"))
        for typ, alias, from_where, base_params, content, columns in parts:
            if score:
                statements.append(f"SELECT {alias}.id,'{typ}' AS type,{alias}.created_at, aureiya_score(?,{content}) AS relevance {from_where}")
                params.extend([query,*base_params])
            else:
                clause = f' AND aureiya_contains(?,{content})=1' if query else ''
                statements.append(f"SELECT {'COUNT(*) AS n' if count else columns} {from_where}{clause}")
                params.extend([*base_params,*([query] if query else [])])
        return ' UNION ALL '.join(statements), params

    @staticmethod
    def _query_text(value):
        if not isinstance(value, str) or len(value)>500:
            raise ValueError('Поиск: текст до 500 символов')
        return value.strip()

    def browse(self, agent, data):
        agent = _agent(agent)
        data = _object(data)
        category = data.get('category','all')
        if not isinstance(category,str) or category not in CATEGORIES:
            raise ValueError('Неизвестный раздел памяти')
        query = self._query_text(data.get('query',''))
        limit, offset = data.get('limit',20),data.get('offset',0)
        if type(limit) is not int or not 1<=limit<=50:
            raise ValueError('Размер страницы: 1–50')
        if type(offset) is not int or not 0<=offset<=2**31-1:
            raise ValueError('Смещение страницы должно быть неотрицательным целым')
        with self.db() as c:
            c.execute('BEGIN')
            summary = self._summary(c,agent)
            if query:
                count_sql,count_params = self._branches(agent,category,query,count=True)
                total = c.execute(f'SELECT SUM(n) FROM ({count_sql})',count_params).fetchone()[0]
            else:
                total = summary['counts'][category]
            sql,params = self._branches(agent,category,query)
            items = [dict(r) for r in c.execute(f'''SELECT * FROM ({sql})
                ORDER BY sort_at DESC, type DESC, ordinal DESC, id DESC LIMIT ? OFFSET ?''',(*params,limit,offset))]
            # Only read excerpts for page IDs after sorting metadata. The transaction
            # preserves the exact current scope used to obtain these IDs.
            excerpts = {}
            for typ,table,field in (('record','aureiya_memory_records','text'),
                                    ('lesson','aureiya_memory_lessons','method')):
                ids = [r['id'] for r in items if r['type']==typ]
                if ids:
                    marks = ','.join('?'*len(ids))
                    for row in c.execute(f'''SELECT id,substr({field},1,280) AS excerpt,
                        length({field})>280 AS truncated FROM {table} WHERE id IN ({marks})''',ids):
                        excerpts[(typ,row['id'])]=(row['excerpt'],bool(row['truncated']))
            own_ids = [r['id'] for r in items if r['type']=='lesson' and not r['shared']]
            recipients = {i:[] for i in own_ids}
            if own_ids:
                marks = ','.join('?'*len(own_ids))
                for row in c.execute(f'''SELECT lesson_id,recipient FROM aureiya_memory_shares
                    WHERE active=1 AND lesson_id IN ({marks}) ORDER BY recipient''',own_ids):
                    recipients[row['lesson_id']].append(row['recipient'])
            for row in items:
                row.pop('ordinal')
                row.pop('sort_at')
                row['shared'] = bool(row['shared'])
                row['excerpt'],row['truncated']=excerpts[(row['type'],row['id'])]
                row['active'] = True
                if row['type']=='record':
                    for key in ('source_id','source_kind','outcome','rating'):
                        row.pop(key)
                    row['provenance']='completed_request' if row['kind']=='result' else 'owner'
                else:
                    row['verification']='owner_review'
                    if row['shared']:
                        row.pop('source_id')
                    else:
                        row['recipients']=recipients[row['id']]
            return {'items':items,'category':category,'query':query,'offset':offset,'limit':limit,
                    'total':total,'has_more':offset+len(items)<total,'counts':summary['counts']}

    def _detail(self,c,agent,typ,ident):
        if typ=='record':
            return {'type':'record','shared':False,**self._record(self._own_record(c,agent,ident))}
        row = c.execute("""SELECT l.*,r.kind AS source_kind FROM aureiya_memory_shares s
            JOIN aureiya_memory_lessons l ON l.id=s.lesson_id
            JOIN aureiya_memory_records r ON r.id=l.source_id AND r.agent=l.agent
            WHERE l.id=? AND s.recipient=? AND s.active=1 AND l.active=1 AND r.active=1
              AND l.outcome='helped' AND l.rating>=4""", (ident,agent)).fetchone()
        if row is not None:
            return {'type':'lesson','shared':True,**self._lesson(c,row,False)}
        return {'type':'lesson','shared':False,**self._lesson(c,self._own_lesson(c,agent,ident))}

    def detail(self,agent,data):
        agent = _agent(agent)
        data = _object(data)
        typ = data.get('type')
        if typ not in ('record','lesson'):
            raise ValueError('Тип записи: record или lesson')
        ident = _text(data.get('id'),'Идентификатор',200)
        with self.db() as c:
            c.execute('BEGIN')
            return self._detail(c,agent,typ,ident)

    def search(self, agent, query):
        agent = _agent(agent)
        query = _text(query, 'Поиск', 500)
        with self.db() as c:
            c.execute('BEGIN')
            sql,params = self._branches(agent,'all',query,score=True)
            rows = c.execute(f'''SELECT id,type,relevance FROM ({sql}) WHERE relevance>0
                ORDER BY relevance DESC,created_at DESC,id DESC LIMIT 30''',params).fetchall()
            return {'query':query,'matches':[dict(self._detail(c,agent,r['type'],r['id']),score=r['relevance']) for r in rows],
                    'method':'lexical'}
