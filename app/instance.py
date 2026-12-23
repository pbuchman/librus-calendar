"""Compose the live runtime using the installation's protected local files."""
from __future__ import annotations

from dataclasses import dataclass
import hmac
import os
from pathlib import Path
import re
import stat
import subprocess
from urllib.parse import urlsplit

from .config import AppConfig, ConfigurationError, load_config
from .core import AppStore, digest, utcnow
from .google_binding import GoogleBindingState
from .planner import PlannerIdentity
from .planner_projection import PlannerProjection, REDACTION_VERSION
from .protected_files import read_protected_bytes
from .responses_planner import ResponsesPlanner, SQLiteBudget, approved_fingerprint, strict_json
from .runtime_contract import RuntimeFailure, SCHEMAS

DEFAULT_DIRECTORY = '.config/librus-calendar'
DEV_DIRECTORY = '.config/librus-calendar-dev'
FINANCIAL = frozenset({'input_microusd_per_million', 'output_microusd_per_million',
                       'day_limit_microusd', 'month_limit_microusd', 'credit_ceiling_microusd', 'credits_only'})
PROVIDER_FINANCIAL_MODE = 'provider-enforced-v1'
PLAN_FIELDS = {
    'provider', 'model', 'project', 'effort', 'prompt_version', 'api_key', 'approved_fingerprint',
    'calendar_binding_sha256', 'projection_key', 'additional_redaction_terms', 'egress_class',
    'context_tokens', 'max_output_tokens', 'input_microusd_per_million', 'output_microusd_per_million',
    'day_limit_microusd', 'month_limit_microusd', 'credit_ceiling_microusd', 'credits_only',
    'owner_data_and_retention_approved',
}


def _private_doc(path, max_size=32_768):
    try:
        value = strict_json(read_protected_bytes(path, max_size))
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ConfigurationError('private_configuration_unavailable') from None


def _sha(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _account_profile(directory, config, *, require_pin=False):
    account_email = ''
    allowed_calendar_id = None
    account_path = directory / 'google-account.json'
    if account_path.exists() or account_path.is_symlink():
        doc = _private_doc(account_path)
        account_email = doc.get('expected_account_email')
        allowed_calendar_id = doc.get('allowed_calendar_id')
        if (set(doc) - {'expected_account_email', 'allowed_calendar_id'}
                or not isinstance(account_email, str)
                or not re.fullmatch(r'[^\s@\x00-\x1f\x7f]+@[^\s@\x00-\x1f\x7f]+', account_email)
                or (config.calendar_owner and account_email.casefold() != config.calendar_owner.casefold())):
            raise ConfigurationError('google_account_required')
        if 'allowed_calendar_id' in doc and (
                not isinstance(allowed_calendar_id, str)
                or not re.fullmatch(r'[!-~]{1,1024}', allowed_calendar_id)
                or allowed_calendar_id.casefold() in {'primary', '.', '..', account_email.casefold()}
                or (config.calendar_id and allowed_calendar_id != config.calendar_id)):
            raise ConfigurationError('google_calendar_pin_invalid')

    if require_pin and allowed_calendar_id is None:
        raise ConfigurationError('google_calendar_pin_required')
    return account_email, allowed_calendar_id


@dataclass(frozen=True)
class Instance:
    config: AppConfig
    directory: Path
    mode: str = 'production'
    expected_account_email: str = ''
    allowed_calendar_id: str | None = None
    predecessor_sub: str | None = None
    require_calendar_pin: bool = False

    def __post_init__(self):
        if self.mode != 'production':
            raise ConfigurationError('invalid_instance_mode')

    @property
    def is_dev(self):
        # A request, host name or optional account pin alone cannot select this policy.
        expected = Path.home() / DEV_DIRECTORY
        return bool(self.directory == expected and self.directory.resolve() == expected
                    and self.require_calendar_pin and self.expected_account_email and self.allowed_calendar_id
                    and not self.config.allow_local and self.config.tailscale_owner)

    def binding_state(self, store):
        from .google_oauth import GoogleBinding
        return GoogleBindingState(store, GoogleBinding, allow_first=True, predecessor_sub=self.predecessor_sub)

    def check_account_profile(self):
        actual = _account_profile(self.directory, self.config, require_pin=self.require_calendar_pin)
        if actual != (self.expected_account_email, self.allowed_calendar_id):
            raise ConfigurationError('google_account_profile_changed')

    def google(self, store):
        from .google_oauth import GoogleOAuth, GoogleOAuthError, GoogleOAuthSettings
        from .sync import sync_lock

        doc = _private_doc(self.directory / 'google-oauth.json')
        if set(doc) != {'client_id', 'client_secret', 'redirect_uri'} or not all(
                isinstance(value, str) and value for value in doc.values()):
            raise ConfigurationError('google_configuration_required')
        url = urlsplit(doc['redirect_uri'])
        if url.netloc not in self.config.allowed_hosts or not self.config.tailscale_owner:
            raise ConfigurationError('google_callback_mismatch')
        expected_email = self.expected_account_email or self.config.calendar_owner
        if not expected_email:
            raise ConfigurationError('google_account_required')
        binding = self.binding_state(store)
        binding.refresh_store()
        settings = GoogleOAuthSettings(**doc, token_directory=self.directory / 'google-tokens',
            tailnet_owner=self.config.tailscale_owner, expected_account_email=expected_email,
            allowed_calendar_id=self.allowed_calendar_id)
        def checked(callback):
            def invoke(*args, **kwargs):
                try:
                    self.check_account_profile()
                except ConfigurationError:
                    raise GoogleOAuthError('google_account_profile_changed') from None
                return callback(*args, **kwargs)
            return invoke

        return GoogleOAuth(settings, read_binding=checked(binding.read), commit_binding=checked(binding.commit),
                           authorize_binding=checked(binding.authorize), confirmation_lease=lambda: sync_lock(store.path),
                           grant_health=binding.probe_status)

    def resume_writes(self, store, *, oauth=None):
        from .sync import sync_lock

        with sync_lock(store.path) as acquired:
            if not acquired:
                raise ConfigurationError('calendar_binding_busy')
            oauth = oauth or self.google(store)
            runtime = build_runtime(self, store, read_only=True, needs_planner=True, record_probe=True, oauth=oauth)
            if runtime.planning_failure:
                raise ConfigurationError(runtime.planning_failure)
            runtime.planner.check_admission()
            runtime.probe()
            oauth.require_verified_for_writes()
            runtime.planner.check_admission()
            return store.set_writes_paused(False)


def instance_directory(path=None, *, environ=None, home=None):
    env = os.environ if environ is None else environ
    root = Path.home() if home is None else Path(home)
    selected = path if path is not None else env.get('LIBRUS_CONFIG_FILE')
    return Path(selected).expanduser().absolute().parent if selected is not None else root / DEFAULT_DIRECTORY


def load_instance(path=None, *, environ=None, home=None, config=None):
    env = os.environ if environ is None else environ
    if env.get('LIBRUS_INSTANCE', 'production') != 'production':
        raise ConfigurationError('invalid_instance_mode')
    directory = instance_directory(path, environ=env, home=home)
    app = config or load_config(path, environ=env)
    require_pin = env.get('LIBRUS_REQUIRE_CALENDAR_PIN', '0')
    if require_pin not in {'0', '1'}:
        raise ConfigurationError('invalid_calendar_pin_requirement')
    account_email, allowed_calendar_id = _account_profile(directory, app, require_pin=require_pin == '1')

    predecessor = None
    pointer = directory / 'google-predecessor.json'
    if pointer.exists() or pointer.is_symlink():
        doc = _private_doc(pointer)
        if (set(doc) != {'calendar_id', 'calendar_owner', 'verified_sub'}
                or (doc['calendar_id'], doc['calendar_owner']) != (app.calendar_id, app.calendar_owner)
                or not isinstance(doc['verified_sub'], str) or not doc['verified_sub']):
            raise ConfigurationError('google_predecessor_unverified')
        predecessor = doc['verified_sub']
    return Instance(app, directory, expected_account_email=account_email, allowed_calendar_id=allowed_calendar_id,
                    predecessor_sub=predecessor, require_calendar_pin=require_pin == '1')


class BoundRuntime:
    """A fixed Calendar port and optional planning port, not a generic agent."""
    direct_calendar = True

    def __init__(self, reader, writer=None, *, planner=None, projection=None, planning_failure=None,
                 store_probe=None):
        self.reader, self.writer = reader, writer
        self.read_only = writer is None
        self.planner, self.planner_projection = planner, projection
        self.planning_failure = planning_failure
        self.store_probe = store_probe

    def plan_agenda(self, _snapshot):
        raise RuntimeFailure(self.planning_failure or 'planner_configuration_required')

    def probe(self):
        from .health_state import ERROR_CODES, PROBE_FIELDS
        sink = getattr(self, 'probe_attempt_sink', None)
        meta = {key: None for key in PROBE_FIELDS}
        meta.update(attempt_number=1, model='google-calendar-rest', effort='none', started_at=utcnow(), result='running')
        if sink:
            sink(meta)
        try:
            result = self.reader.probe()
        except RuntimeFailure as error:
            if self.store_probe:
                self.store_probe(error.code)
            if sink:
                sink(dict(meta, completed_at=utcnow(), result='failed',
                          safe_code=error.code if error.code in ERROR_CODES else 'calendar_write_access_missing'))
            raise
        if self.store_probe:
            self.store_probe()
        if sink:
            sink(dict(meta, completed_at=utcnow(), result='ok'))
        return result

    def read_event(self, event_id, expected_event=None):
        return self.reader.read_event(event_id, expected_event)

    def reset_batch_retry_budget(self, *, deadline):
        reset = getattr(self.reader, 'reset_batch_retry_budget', None)
        if reset is not None:
            reset(deadline=deadline)

    def read_events(self, expected):
        return self.reader.read_events(expected)

    def discover_events(self):
        return self.reader.discover_events()

    def reconcile(self, operation):
        return self.reader.reconcile(operation)

    def execute(self, operation):
        if operation.get('reconcile_only'):
            return self.reconcile(operation)
        if self.writer is None:
            return {'status': 'failed', 'error': self.planning_failure or 'calendar_read_only'}
        return self.writer.execute(operation)


def calendar_binding_digest(binding):
    return digest([binding.sub,binding.owner_email,binding.calendar_id,binding.access_role,binding.data_owner])


def _planner_activation_key(doc, pin):
    return digest(['planner-admission-v3', pin, doc['calendar_binding_sha256'], doc['egress_class'],
                   *(doc[key] for key in ('context_tokens', 'max_output_tokens',
                                           'input_microusd_per_million', 'output_microusd_per_million'))])


def _planner(instance, store, binding):
    from .agenda_compact import CALENDAR_WIRE_VERSION

    path = instance.directory / 'responses.json'
    try:
        doc = _private_doc(path)
    except ConfigurationError:
        raise ConfigurationError('planner_configuration_required') from None
    dev = instance.is_dev
    provider_enforced = not dev and 'financial_policy' in doc
    actual = set(doc) - FINANCIAL if dev else set(doc)
    required = PLAN_FIELDS - FINANCIAL if dev else PLAN_FIELDS
    if provider_enforced:
        required = (PLAN_FIELDS - FINANCIAL) | {'financial_policy'}
    if (actual != required or not _sha(doc['projection_key']) or not _sha(doc['calendar_binding_sha256'])
            or doc['provider'] != 'openai-responses' or doc['model'] != 'gpt-6.1-sol' or doc['effort'] != 'high'):
        raise ConfigurationError('planner_configuration_required')
    if (doc['egress_class'] != 'approved-private-projection-v1'
            or doc['owner_data_and_retention_approved'] is not True
            or not hmac.compare_digest(doc['calendar_binding_sha256'], calendar_binding_digest(binding))):
        raise ConfigurationError('planner_egress_unapproved')
    if dev:
        instance.check_account_profile()
        if (binding.calendar_id != instance.allowed_calendar_id or binding.access_role != 'owner'
                or binding.owner_email.casefold() != instance.expected_account_email.casefold()
                or not binding.data_owner or binding.data_owner.casefold() != binding.owner_email.casefold()):
            raise ConfigurationError('planner_egress_unapproved')
    elif provider_enforced:
        policy = doc['financial_policy']
        confirmations = {'funding_verified', 'hard_limit_verified', 'credits_only'}
        if (not isinstance(policy, dict) or set(policy) != confirmations | {'mode'}
                or policy['mode'] != PROVIDER_FINANCIAL_MODE
                or any(policy[key] is not True for key in confirmations)):
            raise ConfigurationError('planner_budget_configuration_required')
    else:
        if doc['credits_only'] is not True:
            raise ConfigurationError('planner_egress_unapproved')
        day = doc['day_limit_microusd']
        month = doc['month_limit_microusd']
        ceiling = doc['credit_ceiling_microusd']
        if (any(type(value) is not int for value in (day, month, ceiling))
                or not 0 < day <= min(month, 20_000_000) or not month <= ceiling <= 40_000_000):
            raise ConfigurationError('planner_budget_configuration_required')
    projection = PlannerProjection(bytes.fromhex(doc['projection_key']), additional_terms=doc['additional_redaction_terms'])
    identity = PlannerIdentity(doc['provider'], doc['project'], doc['model'], doc['effort'], doc['prompt_version'],
                               REDACTION_VERSION + '.' + projection.policy_fingerprint, CALENDAR_WIRE_VERSION)
    instructions = (SCHEMAS / 'agenda_plan.md').read_text(encoding='utf-8')
    schema = strict_json((SCHEMAS / 'agenda_plan.json').read_bytes())
    pin = approved_fingerprint(identity, instructions, schema)
    if not _sha(doc['approved_fingerprint']) or not hmac.compare_digest(doc['approved_fingerprint'], pin):
        raise ConfigurationError('planner_egress_unapproved')

    reserve = None
    options = {}
    scope = PROVIDER_FINANCIAL_MODE if provider_enforced else 'dev-projection-v1'
    activation = digest([scope, pin, doc['calendar_binding_sha256'], doc['egress_class'],
                         doc['context_tokens'], doc['max_output_tokens']])
    # Existing direct-DEV baselines already include these fields in the hash.
    # Preserve the old identity on upgrade without applying any financial gate.
    if dev and {'input_microusd_per_million', 'output_microusd_per_million'} <= set(doc):
        activation = _planner_activation_key(doc, pin)
    if not dev and not provider_enforced:
        # Keep the existing production policy, ledger and activation hash unchanged.
        budget = SQLiteBudget(store.db, day_limit=day, month_limit=month, total_limit=ceiling,
                              budget_scope=digest(['openai-project', doc['project']]))
        def reserve(amount):
            with store.lock:
                budget.reserve(amount)
        options = {k: doc[k] for k in ('input_microusd_per_million', 'output_microusd_per_million')}
        activation = _planner_activation_key(doc, pin)
    configuration_hash = digest(doc)

    def authorize():
        try:
            instance.check_account_profile()
            if digest(_private_doc(path)) == configuration_hash:
                return
        except (ConfigurationError, UnicodeError):
            pass
        raise RuntimeFailure('planner_egress_unapproved')

    planner = ResponsesPlanner(identity, api_key=doc['api_key'], approved=pin, reserve=reserve,
        context_tokens=doc['context_tokens'], max_output_tokens=doc['max_output_tokens'], timeout=store.config.timeout,
        authorize=authorize, activation_key=activation, development=dev, provider_enforced=provider_enforced, **options)
    return planner, projection


def build_runtime(instance, store, *, read_only=False, needs_planner=False, record_probe=False, oauth=None):
    from .google_calendar import GoogleCalendarReader, GoogleCalendarWriter

    if getattr(store, 'simulation', None):
        raise ConfigurationError('simulation_runtime_forbidden')
    oauth = oauth or instance.google(store)
    binding = oauth.load_active_grant()
    calendar_pin = instance.allowed_calendar_id
    if not binding or (calendar_pin is not None and (
            binding.calendar_id != calendar_pin or binding.access_role != 'owner'
            or binding.calendar_id.casefold() == binding.owner_email.casefold()
            or (instance.expected_account_email and binding.owner_email.casefold() != instance.expected_account_email.casefold())
            or not binding.data_owner or binding.data_owner.casefold() != binding.owner_email.casefold())):
        raise ConfigurationError('google_binding_required')
    if store.calendar_id != binding.calendar_id or store.config.calendar_owner != binding.owner_email:
        raise ConfigurationError('calendar_state_mismatch')

    if not read_only and instance.is_dev is True and store.evaluation_workspace is None:
        from .evaluation_history import attach_capture
        from .evaluation_state import Workspace
        attach_capture(store, Workspace(instance.directory/'evaluation', instance.config.state_path))
    args = binding.calendar_id, binding.owner_email, oauth.token_supplier(binding)
    planner = projection = failure = None
    if needs_planner:
        try:
            planner, projection = _planner(instance, store, binding)
        except (ConfigurationError, RuntimeFailure) as error:
            failure = str(error) if isinstance(error, ConfigurationError) else error.code
    perspective = {'required_access_role': binding.access_role, 'required_data_owner': binding.data_owner,
                   'require_secondary': calendar_pin is not None}
    state = instance.binding_state(store)
    reader = GoogleCalendarReader(*args, **perspective)
    writer = None
    if not read_only and failure is None:
        def authorize_mutation():
            try:
                instance.check_account_profile()
            except ConfigurationError:
                raise RuntimeFailure('calendar_authorization_unavailable') from None
            if planner is not None:
                planner.check_admission()
            with store.lock:
                if store._setting('migration_until') and writer.before_mutation is None:
                    raise RuntimeFailure('calendar_read_only')
                if store._setting('writes_paused', 'true') == 'true':
                    raise RuntimeFailure('calendar_read_only')

        writer = GoogleCalendarWriter(*args, **perspective, authorize_mutation=authorize_mutation)
    probe_sink = (lambda code=None: state.store_probe(binding, code)) if record_probe or not read_only else None
    return BoundRuntime(reader, writer, planner=planner, projection=projection, planning_failure=failure,
                        store_probe=probe_sink)


def _assert_legacy_ingress(instance):
    """Verify the installed root-owned boundary for legacy loopback Serve."""
    receipt_path = '/etc/librus-calendar/isolation.json'
    path = Path(receipt_path)
    try:
        if path.parent.resolve(strict=True) != path.absolute().parent:
            raise ValueError()
        parent = path.parent.stat()
        if parent.st_uid != 0 or parent.st_mode & 0o022:
            raise ValueError()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or not 0 < info.st_size <= 4096:
                raise ValueError()
            receipt = strict_json(stream.read(4097))
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        raise ConfigurationError('tailnet_isolation_unverified') from None
    if len(instance.config.allowed_hosts) != 1 or receipt != {
                   'schema': 1, 'https_host': instance.config.allowed_hosts[0], 'loopback_port': 8795,
                   'owner_checked': True, 'other_tailnet_peer_denied': True, 'outside_tailnet_denied': True,
                   'funnel_disabled': True, 'untrusted_local_tcp_denied': True, 'production_routes_unchanged': True}:
        raise ConfigurationError('tailnet_isolation_unverified')



def _sync_request(socket_path, request_path):
    if not request_path:
        def request_service():
            subprocess.run(['systemctl', '--user', 'start', '--no-block', 'librus-sync.service'],
                           check=True, timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return request_service

    socket = Path(socket_path or '')
    target = Path(request_path)
    parent = socket.parent
    if (not socket.is_absolute() or not target.is_absolute() or target.parent != parent or target == socket
            or target.name == '..' or parent.resolve() != parent):
        raise ConfigurationError('sync_request_path_invalid')

    def request_file():
        directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            root = os.fstat(directory)
            if root.st_uid != os.getuid() or stat.S_IMODE(root.st_mode) != 0o700:
                raise ConfigurationError('sync_request_path_invalid')
            fd = os.open(target.name, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                    raise ConfigurationError('sync_request_path_invalid')
                os.utime(fd, None)
            finally:
                os.close(fd)
        finally:
            os.close(directory)

    return request_file


def create_instance_web():
    from .sentrybox import load_reporter
    from .web import create_app

    instance = load_instance()
    socket = os.environ.get('LIBRUS_WEB_SOCKET')
    store = AppStore(config=instance.config)
    try:
        oauth_path = instance.directory / 'google-oauth.json'
        google = instance.google(store) if oauth_path.exists() or oauth_path.is_symlink() else None
        trusted_serve = None
        if socket:
            from .dev_socket import is_unix_request
            trusted_serve = is_unix_request
        elif google is not None:
            _assert_legacy_ingress(instance)

            def trusted_serve(request):
                _assert_legacy_ingress(instance)
                return request.client is not None and request.client.host in {'127.0.0.1', '::1'}

        resume = (lambda: instance.resume_writes(store, oauth=google)) if google is not None else None
        evaluation = None
        if instance.is_dev is True and socket and google is not None:
            from .evaluation_history import attach_capture
            from .evaluation_state import Workspace
            from .panel import EvaluationPanel
            workspace = Workspace(instance.directory/'evaluation', instance.config.state_path)
            restricted = EvaluationPanel(instance, workspace)
            if restricted.available():
                attach_capture(store, workspace)
                evaluation = restricted
        return create_app(store=store, config=store.config, google_integration=google, allow_write_resume=google is not None,
                          evaluation=evaluation,
                          resume_writes=resume, dev_unix_transport=bool(socket), trusted_serve=trusted_serve,
                          sync_request=_sync_request(socket, os.environ.get('LIBRUS_SYNC_REQUEST_FILE')),
                          sentrybox=load_reporter(instance.directory))
    except BaseException:
        store.close()
        raise
