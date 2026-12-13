"""Record proposal snapshots and apply the three-role decision rules locally."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile


AUTHORS = {'A': 'main', 'B': 'engineer', 'C': 'writer'}
ROLES = tuple(AUTHORS.values())
MIN_ROUNDS = 2
MAX_ROUNDS = 3


def require(condition, message):
    if not condition:
        raise ValueError(message)


def artifact(project, name):
    path = (project / name).resolve()
    require(path.is_relative_to(project) and path.is_file(), 'Use an existing file inside the selected project.')
    content = path.read_text(encoding='utf-8-sig').strip()
    require(content, 'The submitted file is empty.')
    return {'file': path.relative_to(project).as_posix(), 'text': content}


def advance(run, phase, why):
    run['phase'] = phase
    run['history'].append({'round': len(run['rounds']), 'phase': phase, 'reason': why})


def revise(run, why):
    if len(run['rounds']) >= MAX_ROUNDS:
        advance(run, 'human', f'Review round limit reached. {why}')
        return
    slate = {'proposals': {}, 'reviews': {}, 'votes': {}, 'runoff': {}, 'shortlist': []}
    if run['schema'] >= 2:
        slate.update(drafts={}, discussions=[], consultations=[])
    run['rounds'].append(slate)
    run['candidate'] = None
    advance(run, 'collect', why)


def approved(run, reason):
    require(run['candidate'] in AUTHORS, 'Select a candidate before approving it.')
    advance(run, 'write', reason)


def summarize_votes(run, slate, votes, runoff):
    counted = Counter((vote['action'], (vote['rank'] or [None])[0]) for vote in votes.values())
    (action, candidate), count = counted.most_common(1)[0]
    if count >= 2:
        if action == 'select':
            run['candidate'] = candidate
            if len(run['rounds']) < MIN_ROUNDS:
                revise(run, f'{candidate} received {count} votes as the direction for revision.')
            else:
                advance(run, 'main-check', f'{candidate} received {count} votes.')
        elif action == 'revise':
            revise(run, f'{count} votes for revision.')
        elif action == 'search' and len(run['rounds']) >= MAX_ROUNDS:
            advance(run, 'human', f'{count} votes for additional search at the round limit.')
        else:
            advance(run, action, f'{count} votes for {action}.')
        return
    if not runoff and all(vote['action'] == 'select' for vote in votes.values()):
        scores = Counter()
        for vote in votes.values():
            for index, option in enumerate(vote['rank']):
                scores[option] += len(AUTHORS) - 1 - index
        ordered = scores.most_common()
        if ordered[1][1] > ordered[2][1]:
            slate['shortlist'] = [option for option, _ in ordered[:2]]
            advance(run, 'runoff', f'Vote split. Runoff between {", ".join(slate["shortlist"])}.')
            return
    advance(run, 'human', 'The votes did not establish a majority or a clear runoff.')


def status(run):
    slate = run['rounds'][-1]
    ballot = 'runoff' if run['phase'] == 'runoff' else 'votes'
    result = {'schema': run['schema'], 'phase': run['phase'], 'round': len(run['rounds']), 'maxRounds': MAX_ROUNDS,
            'submitted': sorted(slate['proposals']), 'reviews': sum(map(len, slate['reviews'].values())),
            'voted': sorted(slate[ballot]), 'shortlist': slate['shortlist'], 'candidate': run['candidate'],
            'lastDecision': run['history'][-1]}
    if 'drafts' in slate:
        result['draftsSubmitted'] = sorted(slate['drafts'])
        result['discussionPass'] = len(slate['discussions'])
        if slate['discussions']:
            current = slate['discussions'][-1]
            result['commentsSubmitted'] = sorted(current['comments'])
            result['fusionsSubmitted'] = sorted(current['fusions'])
        if run['phase'] == 'consult':
            result['question'] = slate['consultations'][-1]['question']
    if run.get('requirements'):
        result['requirements'] = {'file': run['requirements'][-1]['file'], 'version': len(run['requirements'])}
    if run['phase'].startswith('scope-'):
        issue = run['scopeIssues'][-1]
        result['scopeIssue'] = {key: value for key, value in issue.items() if key != 'votes'}
        result['scopeIssue']['voted'] = sorted(issue['votes'])
        if len(issue['votes']) == len(ROLES):
            result['scopeIssue']['votes'] = issue['votes']
    return result


def shared_discussion(discussion):
    return {key: value for key, value in discussion.items()
            if key not in {'comments', 'fusions'} or len(value) == len(ROLES)}


def bundle(run):
    current = status(run)
    slate = run['rounds'][-1]
    data = {'status': current, 'brief': run['brief'], 'search': run['search'], 'authors': AUTHORS}
    if run.get('requirements'):
        data['requirements'] = run['requirements'][-1]
    if 'drafts' in slate and len(slate['drafts']) == len(ROLES):
        data['drafts'] = slate['drafts']
        data['consultations'] = slate['consultations']
        data['discussions'] = [shared_discussion(item) for item in slate['discussions']]
    if run.get('scopeIssues'):
        data['resolvedScopeIssues'] = [issue for issue in run['scopeIssues'] if 'outcome' in issue]
    if len(slate['proposals']) == len(AUTHORS):
        data['proposals'] = slate['proposals']
    if current['reviews'] == 6:
        data['reviews'] = slate['reviews']
    for name in ('votes', 'runoff'):
        if len(slate[name]) == len(ROLES):
            data[name] = slate[name]
    if len(run['rounds']) > 1:
        previous = run['rounds'][-2]
        data['previousRound'] = {key: previous[key] for key in ('proposals', 'reviews', 'votes', 'runoff')
                                 if key not in {'votes', 'runoff'} or len(previous[key]) == len(ROLES)}
        if previous.get('discussions'):
            data['previousRound']['drafts'] = previous['drafts']
            data['previousRound']['lastDiscussion'] = shared_discussion(previous['discussions'][-1])
            data['previousRound']['consultations'] = previous['consultations']
    if run['phase'] in {'write', 'done'}:
        data['approvedProposal'] = slate['proposals'][run['candidate']]
    return data


def scope_decision(run, args, why):
    phase = run['phase']
    if args.action == 'scope-open':
        require(phase in {'collect', 'discuss', 'fusion', 'route', 'review', 'vote', 'runoff', 'search', 'main-check', 'write'},
                'Open a scope question only during active proposal work.')
        issues = run.setdefault('scopeIssues', [])
        require(args.issue.strip() and all(item['id'] != args.issue for item in issues),
                'Use a new, nonempty issue ID.')
        issues.append({'id': args.issue, 'question': why, 'origin': phase, 'round': len(run['rounds']), 'votes': {}})
        advance(run, 'scope-vote', why)
        return

    require(phase == args.action, 'This scope action is not pending.')
    issue = run['scopeIssues'][-1]
    require(issue['id'] == args.issue, 'This action belongs to a different question.')
    if phase == 'scope-vote':
        votes = issue['votes']
        require(args.role not in votes and (votes or args.role == 'main'),
                'Record main first and each role exactly once.')
        votes[args.role] = {'choice': args.choice, 'reason': why}
        if len(votes) == len(ROLES):
            majority = Counter(vote['choice'] for vote in votes.values()).most_common(1)[0][0]
            issue['majority'] = majority
            advance(run, 'scope-check', f'Three ballots received. Majority: {majority}.')
        return

    if phase == 'scope-check':
        issue['mainDecision'] = {'choice': args.choice, 'reason': why}
        refer = issue['majority'] == 'ask'
        if args.choice == 'veto':
            refer = not refer
        if refer:
            advance(run, 'scope-reply', why)
            return
        outcome = 'keep'
    else:
        issue['humanDecision'] = {'choice': args.choice, 'reason': why}
        outcome = args.choice
    issue['outcome'] = outcome
    if outcome == 'revise':
        require(len(run['rounds']) < MAX_ROUNDS, 'Round limit reached. Record a stop before starting a revised run.')
        revise(run, why)
    else:
        advance(run, 'stopped' if outcome == 'stop' else issue['origin'], why)


def start_discussion(run, why):
    run['rounds'][-1]['discussions'].append({'prompt': why, 'comments': {}, 'fusions': {}})
    advance(run, 'discuss', why)


def discussion_action(run, args, project, why):
    slate = run['rounds'][-1]
    phase = run['phase']
    action = args.action
    require('drafts' in slate, 'This saved run uses the original review workflow.')
    if action in {'comment', 'fusion'}:
        is_comment = action == 'comment'
        require(phase == ('discuss' if is_comment else 'fusion'), 'This submission is not pending.')
        current = slate['discussions'][-1]
        entries = current['comments' if is_comment else 'fusions']
        require(args.role not in entries, 'This role has already submitted in this discussion.')
        entries[args.role] = artifact(project, args.file)
        if len(entries) == len(ROLES):
            advance(run, 'fusion' if is_comment else 'route',
                    'All comments are available to the authors.' if is_comment else 'All three fusion drafts are ready for Main.')
        return
    if action == 'consult-reply':
        require(phase == 'consult', 'No discussion question is waiting for a human reply.')
        issue = slate['consultations'][-1]
        issue['reply'] = why
        advance(run, issue['origin'], why)
        return
    if args.choice == 'human':
        require(phase in {'discuss', 'fusion', 'route'}, 'Consult during discussion or before review.')
        slate['consultations'].append({'question': why, 'origin': phase, 'pass': len(slate['discussions'])})
        advance(run, 'consult', why)
        return
    require(phase == 'route', 'Main routes only after all three fusion drafts are ready.')
    if args.choice == 'review':
        current = slate['discussions'][-1]
        slate['proposals'] = {key: current['fusions'][role] for key, role in AUTHORS.items()}
        advance(run, 'review', why)
    elif args.choice == 'discuss':
        require(len(slate['discussions']) < 2, 'Discussion limit reached. Choose review, search, revise or human.')
        start_discussion(run, why)
    elif args.choice == 'revise':
        revise(run, why)
    elif args.choice == 'search':
        advance(run, 'search' if len(run['rounds']) < MAX_ROUNDS else 'human', why)


def apply(run, args, project):
    slate = run['rounds'][-1]
    phase = run['phase']
    action = args.action
    why = getattr(args, 'reason', '')
    if hasattr(args, 'reason'):
        why = why.strip()
        require(why, 'Record a specific reason.')
    if action.startswith('scope-'):
        scope_decision(run, args, why)
    elif action in {'comment', 'fusion', 'route', 'consult-reply'}:
        discussion_action(run, args, project, why)
    elif action == 'proposal':
        candidate = next(key for key, role in AUTHORS.items() if role == args.role)
        drafts = slate.get('drafts', slate['proposals'])
        require(phase == 'collect' and candidate not in drafts, 'This role has already submitted or proposals are closed.')
        if 'drafts' in slate:
            require(drafts or args.role == 'main', 'Record Main’s independent draft first.')
        drafts[candidate] = artifact(project, args.file)
        if len(drafts) == len(AUTHORS):
            if 'drafts' in slate:
                start_discussion(run, 'Compare the three independent drafts and share decisive evidence.')
            else:
                advance(run, 'review', 'All three proposals are frozen and available for cross-review.')
    elif action == 'review':
        require(phase == 'review' and AUTHORS[args.candidate] != args.role, 'Only cross-reviews of this round are eligible.')
        reviews = slate['reviews'].setdefault(args.candidate, {})
        require(args.role not in reviews, 'This reviewer has already submitted for that candidate.')
        reviews[args.role] = artifact(project, args.file)
        if sum(map(len, slate['reviews'].values())) == 6:
            advance(run, 'vote', 'All six cross-reviews are available for discussion and voting.')
    elif action == 'vote':
        require(phase in {'vote', 'runoff'}, 'Voting is closed.')
        runoff = phase == 'runoff'
        votes = slate['runoff' if runoff else 'votes']
        require(args.role not in votes, 'This role has already voted.')
        if 'drafts' in slate:
            require(votes or args.role == 'main', 'Record Main’s independent ballot first.')
        rank = [item.strip() for item in args.rank.split(',')] if args.rank else []
        options = slate['shortlist'] if runoff else AUTHORS
        if args.choice == 'select':
            require(len(rank) == len(options) and set(rank) == set(options), 'Rank every eligible candidate exactly once.')
        else:
            require(not rank, 'Only select ballots take ranked candidates.')
        votes[args.role] = {'action': args.choice, 'rank': rank, 'reason': why}
        if len(votes) == len(ROLES):
            summarize_votes(run, slate, votes, runoff)
    elif action == 'search':
        require(phase == 'search', 'Additional search is not pending.')
        run['search'].append(artifact(project, args.file))
        if len(run['rounds']) < MAX_ROUNDS:
            revise(run, 'The additional search summary is frozen for all roles.')
        else:
            advance(run, 'human', 'Additional search was recorded at the round limit. Await direction.')
    elif action == 'main-check':
        require(phase == 'main-check', 'Main can accept or veto only the majority-backed candidate.')
        candidate = run['candidate']
        if args.choice == 'pass':
            approved(run, f'Main accepted {candidate}. {why}')
        else:
            revise(run, f'Main vetoed {candidate}. {why}')
    elif action == 'human':
        require(phase == 'human', 'This run is not waiting for a human decision.')
        reason = f'Human decision ({args.choice}). {why}'
        if args.choice == 'approve':
            require(len(slate['proposals']) == len(AUTHORS) and args.candidate, 'A complete submitted slate and a candidate are required.')
            run['candidate'] = args.candidate
            approved(run, reason)
        elif args.choice == 'revise':
            require(len(run['rounds']) < MAX_ROUNDS, 'Round limit reached. A new run can use a revised brief.')
            revise(run, reason)
        else:
            advance(run, 'stopped' if args.choice == 'stop' else 'search', reason)
    elif action == 'finish':
        require(phase == 'write', 'The final draft requires an accepted candidate.')
        run['final'] = artifact(project, args.file)
        advance(run, 'done', 'PI Writer draft accepted by the coordinator.')
    elif action == 'return-draft':
        require(phase == 'write', 'Only an accepted draft can be returned for another review.')
        revise(run, f'The draft changes the approved proposal. {why}')


def atomic_file(path, payload):
    with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=path.parent,
                            prefix='.idea-', suffix='.tmp', delete=False) as temp:
        staged = Path(temp.name)
        temp.write(payload)
    try:
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def export(folder, run):
    require(run['phase'] == 'done', 'Only a completed run can be exported.')
    proposal = folder / 'IDEA_PROPOSAL.md'
    decisions = folder / 'DECISIONS.json'
    atomic_file(proposal, run['final']['text'] + '\n')
    atomic_file(decisions, json.dumps(run, ensure_ascii=False, indent=2) + '\n')
    return {'proposal': str(proposal), 'decisions': str(decisions)}


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--run', required=True)
    commands = parser.add_subparsers(dest='action', required=True)
    for name in ('init', 'proposal', 'comment', 'fusion', 'review', 'search', 'finish'):
        item = commands.add_parser(name)
        if name in ('proposal', 'comment', 'fusion', 'review'):
            item.add_argument('role', choices=ROLES)
        if name == 'review':
            item.add_argument('candidate', choices=AUTHORS)
        item.add_argument('--file', required=True, type=Path)
    for name in ('status', 'bundle', 'export'):
        commands.add_parser(name)
    packet = commands.add_parser('handoff', help='Format a short visible chat assignment for an existing work packet.')
    packet.add_argument('role', choices=ROLES)
    packet.add_argument('--task', required=True, help='One short line naming the concrete deliverable')
    packet.add_argument('--file', type=Path, help='Optional packet containing new material for this task')
    packet.add_argument('--known-version', type=int, help='Requirements version confirmed in this role session for this run')
    for name, choices in (('scope-open', ()), ('scope-vote', ('keep', 'ask')),
                          ('scope-check', ('pass', 'veto')), ('scope-reply', ('keep', 'revise', 'stop'))):
        item = commands.add_parser(name)
        item.add_argument('issue', help='Unique question ID within this run')
        if name == 'scope-vote':
            item.add_argument('role', choices=ROLES)
        if choices:
            item.add_argument('choice', choices=choices)
        item.add_argument('--reason', required=True)
    commands.add_parser('return-draft').add_argument('--reason', required=True)
    commands.add_parser('consult-reply').add_argument('--reason', required=True)
    commands.add_parser('requirements-update').add_argument('--reason', required=True)
    for name, choices in (('vote', ('select', 'search', 'human', 'revise')),
                          ('route', ('review', 'discuss', 'human', 'search', 'revise')),
                          ('main-check', ('pass', 'veto')), ('human', ('approve', 'revise', 'search', 'stop'))):
        item = commands.add_parser(name)
        if name == 'vote':
            item.add_argument('role', choices=ROLES)
            item.add_argument('--rank', default='')
        if name == 'human':
            item.add_argument('--candidate', choices=AUTHORS)
        item.add_argument('choice', choices=choices)
        item.add_argument('--reason', required=True)
    return parser.parse_args()


def main(args):
    project = args.project.expanduser().resolve()
    require(project.is_dir(), 'Use an existing project directory.')
    require(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?', args.run), 'Use a lowercase run ID of up to 64 letters, digits, or hyphens.')
    folder = (project / 'idea-proposal' / args.run).resolve()
    ledger = folder / 'workflow.sqlite3'
    require(folder.is_relative_to(project) and ledger.resolve().is_relative_to(folder), 'The run must remain inside the project.')
    if args.action == 'init':
        brief = artifact(project, args.file)
        requirements_path = Path('notes') / args.run / 'REQUIREMENTS.md'
        require((project / requirements_path).is_file(), f'Main must first write {requirements_path.as_posix()}.')
        requirements = artifact(project, requirements_path)
        require((project / args.file).resolve() != (project / requirements_path).resolve(),
                'Keep the literature brief in a separate file from the requirements.')
        folder.mkdir(parents=True, exist_ok=True)
    else:
        require(ledger.is_file(), 'This run has not been initialized. Use init with the shared brief.')
    with closing(sqlite3.connect(ledger, timeout=5)) as database, database:
        database.execute('BEGIN IMMEDIATE')
        database.execute('CREATE TABLE IF NOT EXISTS workflow (id INTEGER PRIMARY KEY, document TEXT NOT NULL)')
        row = database.execute('SELECT document FROM workflow WHERE id = 1').fetchone()
        if args.action == 'init':
            require(row is None, 'This run already exists. Use status to resume it.')
            run = {'schema': 3, 'rounds': [], 'history': [], 'candidate': None, 'brief': brief, 'search': [],
                   'requirements': [dict(requirements, version=1, reason='Original assignment')]}
            revise(run, 'The shared brief is frozen.')
        else:
            require(row, 'This run has no saved state.')
            run = json.loads(row[0])
            if args.action == 'bundle':
                return bundle(run)
            if args.action == 'handoff':
                require(run['phase'] not in {'done', 'stopped'}, 'This run is closed.')
                title = args.task.strip()
                require(0 < len(title) <= 100 and len(title.splitlines()) == 1,
                        'Give the task a short single-line title (100 characters or fewer).')
                lines = [title]
                if run.get('requirements'):
                    req = run['requirements'][-1]
                    require(artifact(project, req['file'])['text'] == req['text'], 'Register the updated requirements first.')
                    if args.known_version != req['version']:
                        lines.append(f"需求 v{req['version']}：{req['file']}")
                elif args.known_version is None:
                    lines.append(f"共享简报：{run['brief']['file']}")
                if args.file:
                    lines.append(artifact(project, args.file)['file'])
                return {'text': '\n'.join(lines)}
            if args.action == 'status':
                return status(run)
            if args.action == 'export':
                return export(folder, run)
            if args.action == 'requirements-update':
                require(run.get('requirements'), 'This saved run uses its original shared brief.')
                require(run['phase'] not in {'done', 'stopped'}, 'This run is closed.')
                reason = args.reason.strip()
                require(reason, 'Record the user clarification or decision behind the revision.')
                versions = run['requirements']
                updated = artifact(project, versions[-1]['file'])
                require(updated['text'] != versions[-1]['text'], 'The requirements are already current.')
                versions.append(dict(updated, version=len(versions) + 1, reason=reason,
                                     round=len(run['rounds']), phase=run['phase']))
                advance(run, run['phase'], f'Requirements v{len(versions)}: {reason}')
            else:
                if run.get('requirements'):
                    latest = run['requirements'][-1]
                    require(artifact(project, latest['file'])['text'] == latest['text'],
                            'Requirements changed on disk. Reconcile and record the revision before continuing.')
                apply(run, args, project)
        database.execute('INSERT OR REPLACE INTO workflow VALUES (1, ?)', (json.dumps(run, ensure_ascii=False),))
    if args.action == 'finish':
        return {**status(run), **export(folder, run)}
    return status(run)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        print(json.dumps(main(cli()), ensure_ascii=False, indent=2))
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f'Error: {error}', file=sys.stderr)
        sys.exit(1)
