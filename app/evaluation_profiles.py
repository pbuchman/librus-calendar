"""Fixed OpenAI experiment profiles. Rates are reporting metadata, never spending limits."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json

PRICE_DATE = '2026-12-16'
ORIGINAL = 'agenda-wire-v1'
COMPACT = 'agenda-compact-v2.1'


@dataclass(frozen=True)
class Rates:
    input: str
    cached: str
    output: str
    cache_write: str | None = None
    long_after: int | None = None


@dataclass(frozen=True)
class Profile:
    name: str
    model: str
    effort: str
    wire: str
    rates: Rates
    price_date: str = PRICE_DATE


# Standard processing; source URLs and expiry checks are in the deployment guide.
SOL = Rates('2', '0.1', '10', '2.5', 272000)
CANDIDATES = {'gpt-6-luna': Rates('0.1', '0.01', '0.5', '0.125', 272000),
              'gpt-6.1-terra': Rates('1', '0.05', '5', '1.25', 272000)}


def resolve_profile(name, *, approved_model=None):
    if name in ('A', 'B') and approved_model in (None, 'gpt-6.1-sol'):
        return Profile(name, 'gpt-6.1-sol', 'high', ORIGINAL if name == 'A' else COMPACT, SOL)
    if name == 'C' and approved_model in CANDIDATES:
        return Profile(name, approved_model, 'high', COMPACT, CANDIDATES[approved_model])
    raise ValueError('evaluation_profile_unapproved')


def usage_parts(usage, *, need_writes=False):
    if not usage or not isinstance(usage, dict):
        return None
    total, output = usage.get('input_tokens'), usage.get('output_tokens')
    details = usage.get('input_tokens_details') or {}
    cached = details.get('cached_tokens')
    written = details.get('cache_write_tokens', None if need_writes else 0)
    reasoning = (usage.get('output_tokens_details') or {}).get('reasoning_tokens', 0)
    parts = total, output, cached, written, reasoning
    if (any(n is not None and (type(n) is not int or n < 0) for n in parts)
            or total is not None and (cached or 0) + (written or 0) > total
            or output is not None and (reasoning or 0) > output):
        raise ValueError('evaluation_usage_invalid')
    return None if None in parts else parts[:4]


def usage_cost(usage, rates):
    """USD at dated list prices. None is not free; unknown components stay unknown."""
    parts = usage_parts(usage, need_writes=rates.cache_write is not None)
    if parts is None:
        return None
    total, output, cached, written = parts
    if written and rates.cache_write is None:
        raise ValueError('evaluation_usage_invalid')
    large = rates.long_after is not None and total > rates.long_after
    inputs = ((total - cached - written) * Decimal(rates.input) + cached * Decimal(rates.cached)
              + written * Decimal(rates.cache_write or '0'))
    return (inputs * (2 if large else 1)
            + output * Decimal(rates.output) * (Decimal('1.5') if large else 1)) / 1_000_000


def _sample_cost(rates, samples, *, write=False):
    return sum((usage_cost(dict(input_tokens=tokens, output_tokens=out, input_tokens_details={
        'cached_tokens': 0, 'cache_write_tokens': tokens if write else 0}), rates)
        for tokens, out in samples), Decimal(0))


def choose_candidate(approved, samples):
    if not approved or not samples:
        raise ValueError('evaluation_no_approved_candidate')
    profiles = [resolve_profile('C', approved_model=m) for m in approved]
    cheaper = [p for p in profiles if _sample_cost(p.rates, samples) < _sample_cost(SOL, samples)]
    if not cheaper:
        raise ValueError('evaluation_no_cheaper_candidate')
    return min(cheaper, key=lambda p: (_sample_cost(p.rates, samples), p.effort != 'high', p.model))


def estimate(manifest, profiles):
    """Offline scenarios per changed hour, never tokens measured by the provider."""
    from .core import WARSAW
    from dataclasses import asdict
    hours = {}
    cutoff = (datetime.fromisoformat(manifest['end']).replace(tzinfo=WARSAW).astimezone(timezone.utc)
              if manifest.get('end') else None)
    for version in [*manifest['versions'], *manifest.get('choices', [])]:
        when = datetime.fromisoformat(version.get('visible_at') or version['stamp']).astimezone(timezone.utc)
        tick = when.replace(minute=0, second=0, microsecond=0)
        if tick < when:
            tick += timedelta(hours=1)
        if cutoff and tick >= cutoff:
            continue
        row = hours.setdefault(tick, dict(changed=0, sources=set(), choices=0))
        row['changed'] += len(json.dumps(version,ensure_ascii=False).encode())
        if 'source' in version:
            row['sources'].add(version['source'].get('id') or str(len(row['sources'])))
        else:
            row['choices'] += 1
    if not hours or not any(row['sources'] for row in hours.values()):
        raise ValueError('evaluation_no_comparable_source')
    # Offline calibration: the full contract, schema and framing contribute about 5k;
    # A has ~84 tokens/catalog row, ~520/event, ~165/example in the mixed fixture.
    # No assumed compaction savings. The upper scenario is not a spending cap.
    low, high, known, examples = [], [], set(), 0
    for _, row in sorted(hours.items()):
        known.update(row['sources'])
        examples = min(examples + row['choices'], 50)
        n = len(known)
        common = 5000 + 85*n + 175*examples
        low.append((common + 520*((n+4)//5) + row['changed']//3, 800))
        high.append((common + 550*n + row['changed'], 3000))
    results = {}
    for profile in profiles:
        if profile != resolve_profile(profile.name, approved_model=profile.model):
            raise ValueError('evaluation_profile_unapproved')
        results[profile.name] = dict(low=str(_sample_cost(profile.rates, low)),
                                     high=str(_sample_cost(profile.rates, high, write=True)),
                                     input_low=sum(i for i,_ in low), input_high=sum(i for i,_ in high),
                                     output_low=sum(o for _,o in low), output_high=sum(o for _,o in high),
                                     calls=len(low), model=profile.model, effort=profile.effort,
                                     rates_per_million=asdict(profile.rates))
    return dict(profiles=results, price_date=PRICE_DATE, covered_by_credits=None,
                low=sum(Decimal(r['low']) for r in results.values()),
                high=sum(Decimal(r['high']) for r in results.values()),
                assumptions=('One task per changed hour; no cache hits or assumed compaction. '
                             '5k framing + 85/catalog row + 175/example. Lower: 1 event/5 sources, '
                             '3 bytes/token on changes, 800 output. Upper: 1 event/source, '
                             '1 byte/token, 3000 output, all cache writes. Not bounds: '
                             'calendar transitions and deferred input can add tasks.'))


def estimate_identity(manifest, profiles, base, binding):
    """The delivered quote must refer to this exact set of profiles, rates and source set."""
    from .core import digest
    from .instance import calendar_binding_digest
    material = dict(dataset=manifest['dataset_id'],binding=calendar_binding_digest(binding),
                    profiles={p.name: experiment_pin(base,p)[1] for p in profiles},
                    estimate=estimate(manifest,profiles))
    return digest(json.loads(json.dumps(material,default=str)))


def live_binding(instance):
    """Read only the existing grant pointer and its calendar binding, never an OAuth token."""
    from contextlib import closing
    from .config import ConfigurationError
    from .google_binding import _binding, SETTING
    from .google_oauth import GoogleBinding
    from .responses_planner import strict_json
    import sqlite3
    if not instance.is_dev:
        raise ConfigurationError('evaluation_dev_required')
    instance.check_account_profile()
    path = instance.config.state_path
    if path.resolve() != path or path.stat().st_nlink != 1:
        raise ConfigurationError('evaluation_dev_required')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        data = dict(db.execute('SELECT key,value FROM settings WHERE key IN (?,?,?)',
                               (SETTING, 'calendar_binding', 'calendar_owner_binding')))
    try:
        binding = GoogleBinding(**_binding(strict_json(data[SETTING].encode())))
    except (TypeError, ValueError, KeyError) as exc:
        raise ConfigurationError('evaluation_dev_binding_required') from exc
    if (binding.calendar_id != instance.allowed_calendar_id or binding.calendar_id != data.get('calendar_binding')
            or binding.owner_email != data.get('calendar_owner_binding')
            or binding.owner_email.casefold() != instance.expected_account_email.casefold()
            or binding.data_owner.casefold() != binding.owner_email.casefold()):
        raise ConfigurationError('evaluation_dev_binding_required')
    return binding


def experiment_pin(base, profile, *, local_policy=None):
    from dataclasses import replace
    from .runtime_contract import SCHEMAS
    from .responses_planner import approved_fingerprint, strict_json
    if not base.development or profile != resolve_profile(profile.name, approved_model=profile.model):
        raise ValueError('evaluation_profile_unapproved')
    identity = replace(base.identity, model=profile.model, effort=profile.effort, input_version=profile.wire,
                       redaction_version=base.identity.redaction_version + '.evaluation1')
    instructions = (SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8') if local_policy is None else local_policy
    schema = strict_json((SCHEMAS / 'agenda_plan.json').read_bytes())
    return identity, approved_fingerprint(identity, instructions, schema)


EVIDENCE = ('project_access', 'provider_enforcement', 'funding', 'estimate_delivery', 'owner_approval')


def experiment_planner(instance, binding, profile, dataset, *, local_series=None, local_policy=None):
    """No live store is passed to the replay. A protected, scoped receipt is mandatory."""
    from types import SimpleNamespace
    from .config import ConfigurationError
    from .core import digest
    from .evaluation_state import identifier
    from .instance import _planner, _private_doc, _sha, calendar_binding_digest
    from .runtime_contract import RuntimeFailure
    import sqlite3
    if not instance.is_dev or not _sha(dataset) or binding != live_binding(instance):
        raise ConfigurationError('evaluation_dev_required')
    base, projection = _planner(instance, SimpleNamespace(config=instance.config), binding)
    if local_policy is not None and (local_series is None or profile.name != 'A' or not local_policy):
        raise RuntimeFailure('planner_egress_unapproved')
    identity, pin = experiment_pin(base, profile, local_policy=local_policy)
    path = instance.directory / 'evaluation-approval.json'
    if local_series is not None:
        from .evaluation_state import private_directory
        root = private_directory(instance.directory / 'evaluation')
        path = private_directory(root / ('local-' + identifier(local_series))) / path.name
    scope = _private_doc(path)
    if local_series is not None and (scope.get('series_id') != local_series or
                                     set(scope.get('profiles', {})) != {'A'}):
        raise RuntimeFailure('planner_egress_unapproved')
    observed = digest(scope)
    if (set(scope) != {'series_id', 'dataset', 'profiles', 'binding', 'valid_until', 'evidence', 'estimate_id'}
            or not _sha(scope['estimate_id'])
            or scope['dataset'] != dataset or scope['binding'] != calendar_binding_digest(binding)
            or not isinstance(scope['profiles'], dict) or set(scope['profiles']) - {'A', 'B', 'C'}
            or scope['profiles'].get(profile.name) != pin or not isinstance(scope['evidence'], dict)
            or set(scope['evidence']) != set(EVIDENCE) or not all(_sha(x) for x in scope['evidence'].values())):
        raise RuntimeFailure('planner_egress_unapproved')
    series_id = identifier(scope['series_id'])
    try:
        expiration = datetime.fromisoformat(scope['valid_until'])
        if expiration.tzinfo is None:
            raise ValueError()
    except (ValueError, TypeError):
        raise RuntimeFailure('planner_egress_unapproved') from None
    ordinary = base._authorize

    def authorize():
        try:
            ordinary()
            if (expiration > datetime.now(timezone.utc) and digest(_private_doc(path)) == observed
                    and live_binding(instance) == binding):
                return
        except (ConfigurationError, ValueError, OSError, sqlite3.Error):
            pass
        raise RuntimeFailure('planner_egress_unapproved')

    authorize()
    base.identity, base._approved, base._authorize = identity, pin, authorize
    base.projection, base.profile, base.series_id, base.dataset = projection.for_evaluation(), profile, series_id, dataset
    return base
