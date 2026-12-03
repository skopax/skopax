import copy
import json
import re
from pathlib import Path

import jsonschema
import pytest
import yaml

import skopax
from tests.yaml_kit import yaml_comment_lines
from tools import release_version

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / 'charts' / 'skopax'
TEMPLATES = CHART / 'templates'
EXAMPLES = ROOT / 'examples' / 'k8s' / 'helm'
WORKFLOWS = ROOT / '.github' / 'workflows'
PINNED = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}')
HELM_VERSION = re.compile(r'v\d+\.\d+\.\d+')
HELM_SHA256 = re.compile(r'[0-9a-f]{64}')
HELM_URL = 'https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz'
RANDOM_FUNCTIONS = ('randAlphaNum', 'randAlpha', 'randNumeric', 'randAscii', 'randBytes', 'uuidv4', 'genPrivateKey', 'genCA', 'genSelfSignedCert', 'genSignedCert', 'derivePassword', 'lookup')
CHART_PERMISSIONS = {'contents': 'read', 'packages': 'write', 'id-token': 'write', 'attestations': 'write'}
OPENERS = re.compile(r'^(?:if|range|with|define|block)\b')
EXAMPLE_FILES = ('values.yaml', 'values-mongodb-in-cluster.yaml', 'values-ingress.yaml')


def read(path: Path) -> str:
    return path.read_text(encoding='utf-8')


def load(path: Path):
    return yaml.safe_load(read(path))


def chart() -> dict:
    return load(CHART / 'Chart.yaml')


def values() -> dict:
    return load(CHART / 'values.yaml')


def schema() -> dict:
    return json.loads(read(CHART / 'values.schema.json'))


def template(name: str) -> str:
    return read(TEMPLATES / name)


def all_templates() -> dict[str, str]:
    return {p.name: read(p) for p in sorted(TEMPLATES.iterdir()) if p.is_file()}


def merged(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        out[key] = merged(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def errors(candidate: dict) -> list[str]:
    return [e.message for e in jsonschema.Draft7Validator(schema()).iter_errors(candidate)]


def load_workflow(name: str) -> dict:
    return load(WORKFLOWS / name)


def steps(doc: dict, job: str) -> list[dict]:
    return doc['jobs'][job].get('steps', [])


def runs(doc: dict, job: str) -> str:
    return '\n'.join(s['run'] for s in steps(doc, job) if 'run' in s)


def action_blocks(text: str) -> list[str]:
    return [m.strip(' -\n\t') for m in re.findall(r'\{\{(.*?)\}\}', text, flags=re.S)]


def unbalanced(text: str) -> int:
    depth = 0
    for block in action_blocks(text):
        if block.startswith('/*'):
            continue
        if OPENERS.match(block):
            depth += 1
        elif block == 'end':
            depth -= 1
        if depth < 0:
            return depth
    return depth


def test_chart_metadata_follows_the_package_version_and_carries_no_personal_data():
    # given
    meta = chart()
    expected = release_version.release_tag(skopax.__version__).removeprefix('v')
    text = read(CHART / 'Chart.yaml')

    # then
    assert meta['apiVersion'] == 'v2' and meta['type'] == 'application' and meta['name'] == 'skopax'
    assert meta['version'] == expected
    assert meta['appVersion'] == expected
    assert re.fullmatch(r'\d+\.\d+\.\d+(-rc\.\d+)?', meta['version'])
    assert meta['kubeVersion'].startswith('>=')
    assert meta['home'] == 'https://skopax.io'
    assert meta['sources'] == ['https://github.com/skopax/skopax']
    assert meta['annotations']['artifacthub.io/license'] == 'AGPL-3.0-only'
    assert meta['maintainers'] and all(set(m) == {'name', 'url'} for m in meta['maintainers'])
    assert '@' not in text.replace('artifacthub.io/', '')
    assert 'icon' not in meta or meta['icon'].startswith('https://raw.githubusercontent.com/skopax/skopax/')
    assert yaml_comment_lines(text) == []


def test_the_chart_version_is_pinned_to_the_current_release_like_the_package():
    # given
    meta = chart()

    # then
    assert meta['version'] == meta['appVersion'] == skopax.__version__ == '0.8.10'


def test_the_values_schema_is_valid_json_schema_and_the_default_and_example_values_pass_it():
    # given
    candidate = schema()
    examples = [load(EXAMPLES / name) for name in EXAMPLE_FILES]

    # when
    jsonschema.Draft7Validator.check_schema(candidate)

    # then
    assert candidate['$schema'].endswith('draft-07/schema#')
    assert candidate['additionalProperties'] is False
    assert errors(values()) == []
    assert [errors(merged(values(), e)) for e in examples] == [[], [], []]


@pytest.mark.parametrize('change', [
    {'unknownSetting': True},
    {'replicaCount': 'two'},
    {'replicaCount': -1},
    {'image': {'pullPolicy': 'Sometimes'}},
    {'image': {'digest': 'sha256:short'}},
    {'forwardedAllowIps': '*'},
    {'forwardedAllowIps': '0.0.0.0/0'},
    {'forwardedAllowIps': '::/0'},
    {'forwardedAllowIps': '10.0.0.0/8,0.0.0.0/0'},
    {'service': {'port': 0}},
    {'secrets': {'secretKey': 'short'}},
    {'strategy': {'type': 'Sideways'}},
    {'ingress': {'enabled': 'yes'}},
    {'podSecurityContext': 'root'},
    {'serviceAccount': {'create': 'maybe'}},
])
def test_the_values_schema_refuses_wrong_values(change):
    # when
    found = errors(merged(values(), change))

    # then
    assert found != []


def test_the_pod_and_container_security_defaults_match_the_embed_example():
    # given
    found = values()
    embed = load(ROOT / 'examples' / 'k8s' / 'embed' / 'deployment.yaml')['spec']['template']['spec']
    deployment = template('deployment.yaml')

    # then
    assert found['podSecurityContext'] == {'runAsNonRoot': True, 'runAsUser': 1001, 'runAsGroup': 1001, 'fsGroup': 1001, 'seccompProfile': {'type': 'RuntimeDefault'}}
    assert found['securityContext'] == {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']}}
    dockerfile_user = int(re.search(r'^USER (\d+)$', read(ROOT / 'Dockerfile'), re.MULTILINE)[1])
    assert found['podSecurityContext']['runAsUser'] == found['podSecurityContext']['runAsGroup'] == found['podSecurityContext']['fsGroup'] == dockerfile_user
    assert embed['containers'][0]['securityContext'] == found['securityContext']
    assert found['serviceAccount']['automount'] is False
    assert 'toYaml .Values.podSecurityContext' in deployment
    assert 'toYaml .Values.securityContext' in deployment
    assert 'automountServiceAccountToken' in deployment
    assert 'mountPath: /tmp' in deployment and 'emptyDir' in deployment


def test_the_default_deployment_settings_follow_the_operations_guide():
    # given
    found = values()
    deployment = template('deployment.yaml')

    # then
    assert found['replicaCount'] == 1
    assert found['strategy'] == {'type': 'Recreate'}
    assert found['image']['repository'] == 'ghcr.io/skopax/skopax'
    assert found['image']['tag'] == '' and found['image']['digest'] == ''
    assert found['livenessProbe']['httpGet']['path'] == '/actuator/health/liveness'
    assert found['readinessProbe']['httpGet']['path'] == '/actuator/health/readiness'
    assert found['startupProbe']['httpGet']['path'] == '/actuator/health/liveness'
    assert found['resources']['requests'] and 'cpu' not in found['resources'].get('limits', {})
    assert found['service'] == {'port': 80, 'annotations': {}}
    assert 'default .Chart.AppVersion .Values.image.tag' in all_templates()['_helpers.tpl']
    assert 'containerPort: 8080' in deployment


def test_secrets_come_from_an_existing_secret_by_default_and_are_never_generated():
    # given
    found = values()
    texts = all_templates()
    secret = texts['secret.yaml']

    # then
    assert found['secrets']['existingSecret'] == ''
    assert found['secrets']['secretKey'] == '' and found['secrets']['mongoUri'] == ''
    assert found['secrets']['secretKeyKey'] == 'secret-key' and found['secrets']['mongoUriKey'] == 'mongo-uri'
    assert [name for name, text in texts.items() for word in RANDOM_FUNCTIONS if word in text] == []
    assert secret.lstrip().startswith('{{- if')
    assert 'b64enc' in secret and '.Values.secrets.secretKey' in secret and '.Values.secrets.mongoUri' in secret
    assert 'SKOPAX_SECRET_KEY' in texts['deployment.yaml'] and 'MONGO_URI' in texts['deployment.yaml']
    assert texts['deployment.yaml'].count('secretKeyRef') >= 2


def test_required_values_are_guarded_so_the_render_fails_with_a_message():
    # given
    texts = all_templates()
    helpers = texts['_helpers.tpl']

    # then
    assert 'required' in helpers and '.Values.baseUrl' in helpers
    assert 'fail' in helpers
    assert 'must be different keys' in helpers
    assert 'secrets.existingSecret' in helpers and 'secrets.secretKey' in helpers and 'secrets.mongoUri' in helpers
    assert 'forwardedAllowIps' in helpers and 'ingress.enabled' in helpers
    assert 'skopax.validate' in texts['deployment.yaml']
    for name in ('SKOPAX_SECRET_KEY', 'MONGO_URI', 'SKOPAX_BASE_URL'):
        assert name in helpers


def test_forwarded_headers_are_set_only_from_an_explicit_range_and_never_a_wildcard():
    # given
    found = values()
    deployment = template('deployment.yaml')

    # then
    assert found['forwardedAllowIps'] == ''
    assert 'FORWARDED_ALLOW_IPS' in deployment and '.Values.forwardedAllowIps' in deployment
    assert errors(merged(found, {'forwardedAllowIps': '10.0.0.0/8'})) == []
    assert errors(merged(found, {'forwardedAllowIps': '*'})) != []


def test_the_optional_objects_are_off_by_default_and_each_has_a_template():
    # given
    found = values()
    texts = all_templates()

    # then
    assert found['ingress']['enabled'] is False
    assert found['networkPolicy']['enabled'] is False
    assert found['serviceAccount']['create'] is False
    assert found['rbac']['create'] is False
    for name, flag in (('ingress.yaml', '.Values.ingress.enabled'), ('networkpolicy.yaml', '.Values.networkPolicy.enabled'),
                       ('serviceaccount.yaml', '.Values.serviceAccount.create'), ('rbac.yaml', '.Values.rbac.create')):
        assert texts[name].lstrip().startswith('{{- if') and flag in texts[name].splitlines()[0]
    assert {'deployment.yaml', 'service.yaml', 'secret.yaml', 'configmap.yaml', 'NOTES.txt', '_helpers.tpl'} <= set(texts)


def test_the_read_only_role_matches_the_kubernetes_plugin_example_exactly():
    # given
    rbac = template('rbac.yaml')
    docs = read(ROOT / 'docs' / 'plugins.md')
    example = yaml.safe_load(re.search(r'```yaml\n(apiVersion: rbac.authorization.k8s.io/v1\nkind: ClusterRole\n.*?)\n---', docs, flags=re.S)[1])
    body = rbac.split('rules:\n', 1)[1].split('---', 1)[0]

    # when
    rules = yaml.safe_load('rules:\n' + body)['rules']

    # then
    assert rules == example['rules']
    assert not any('*' in json.dumps(rule) for rule in rules)
    assert 'secrets' not in json.dumps(rules)
    assert all(set(rule['verbs']) <= {'get', 'list'} for rule in rules)
    assert 'ClusterRoleBinding' in rbac and 'kind: ServiceAccount' in rbac
    assert '.Values.serviceAccount.automount' in template('deployment.yaml') and '.Values.rbac.create' in template('deployment.yaml')


def test_the_read_only_role_lets_the_nodes_page_read_jobs_and_cronjobs_and_nothing_more_there():
    # given
    rbac = template('rbac.yaml')
    rules = yaml.safe_load('rules:\n' + rbac.split('rules:\n', 1)[1].split('---', 1)[0])['rules']

    # when
    batch = [rule for rule in rules if 'batch' in rule['apiGroups']]
    touched = {(group, resource) for rule in rules for group in rule['apiGroups'] for resource in rule['resources']}

    # then
    assert batch == [{'apiGroups': ['batch'], 'resources': ['jobs', 'cronjobs'], 'verbs': ['get', 'list']}]
    assert not any(verb in json.dumps(rules) for verb in ('watch', 'create', 'update', 'patch', 'delete', 'deletecollection', 'impersonate', 'escalate', 'bind', '*'))
    assert ('', 'secrets') not in touched and ('batch', 'pods') not in touched and ('', 'pods') in touched
    assert [rule['verbs'] for rule in rules if 'pods' in rule['resources'] and '' in rule['apiGroups']] == [['get', 'list']]


def test_the_network_policy_needs_named_sources_and_closes_egress_only_when_asked():
    # given
    policy = template('networkpolicy.yaml')
    helpers = template('_helpers.tpl')

    # then
    assert values()['networkPolicy'] == {'enabled': False, 'ingressFrom': [], 'egress': []}
    assert 'networkPolicy.ingressFrom' in helpers and 'fail' in helpers
    assert 'policyTypes' in policy and 'Egress' in policy and '.Values.networkPolicy.egress' in policy


def test_the_settings_file_is_mounted_from_a_config_map_at_the_documented_path():
    # given
    config = template('configmap.yaml')
    deployment = template('deployment.yaml')

    # then
    assert values()['settingsFile'] == ''
    assert '.Values.settingsFile' in config and 'skopax.yaml' in config
    assert 'mountPath: /etc/skopax' in deployment and 'readOnly: true' in deployment
    assert 'SKOPAX_CONFIG_FILE' not in deployment


def test_every_template_action_block_is_balanced():
    # given
    texts = all_templates()

    # then
    assert {name: unbalanced(text) for name, text in texts.items()} == {name: 0 for name in texts}


def test_the_balance_check_sees_a_missing_end():
    # given
    broken = '{{- if .Values.a }}\nx\n{{- range .Values.b }}\n{{- end }}\n'

    # then
    assert unbalanced(broken) == 1
    assert unbalanced('{{- end }}') == -1


def test_the_chart_files_carry_no_comments_and_are_ascii():
    # given
    paths = [p for p in CHART.rglob('*') if p.is_file()] + [EXAMPLES / name for name in EXAMPLE_FILES] + [EXAMPLES / 'README.md']
    texts = {str(p.relative_to(ROOT)): read(p) for p in paths}

    # when
    commented = {name: yaml_comment_lines(text) for name, text in texts.items() if name.endswith(('values.yaml', 'Chart.yaml')) or name.startswith('examples/') and name.endswith('.yaml')}
    template_comments = [name for name, text in texts.items() if '{{/*' in text or '{{- /*' in text]
    odd = [name for name, text in texts.items() if not text.isascii()]

    # then
    assert {name: lines for name, lines in commented.items() if lines} == {}
    assert template_comments == []
    assert odd == []
    assert len(texts) >= 14


def test_the_example_values_set_the_minimum_and_name_no_real_secret():
    # given
    minimum = load(EXAMPLES / 'values.yaml')
    mongo = load(EXAMPLES / 'values-mongodb-in-cluster.yaml')
    ingress = load(EXAMPLES / 'values-ingress.yaml')

    # then
    assert minimum['baseUrl'] == 'https://skopax.example.com'
    assert minimum['secrets']['existingSecret'] == 'skopax'
    assert 'secretKey' not in minimum['secrets'] and 'mongoUri' not in minimum['secrets']
    assert mongo['baseUrl'] == 'https://skopax.example.com' and 'mongodb-0' not in read(EXAMPLES / 'values-mongodb-in-cluster.yaml')
    assert ingress['ingress']['enabled'] is True and ingress['forwardedAllowIps'] != '*'
    assert ingress['ingress']['tls'][0]['secretName']


def test_the_chart_readme_documents_every_top_level_value_and_the_secret_key_warning():
    # given
    readme = read(CHART / 'README.md')
    top = list(values())

    # then
    assert [key for key in top if f'`{key}' not in readme] == []
    assert 'helm install skopax oci://ghcr.io/skopax/charts/skopax' in readme
    assert 'SKOPAX_SECRET_KEY' in readme and 'never generated' in readme.lower()
    assert 'helm upgrade' in readme and 'helm uninstall' in readme
    assert readme.isascii()


def test_the_operations_guide_and_the_readme_point_to_the_chart():
    # given
    operations = read(ROOT / 'docs' / 'operations.md')
    readme = read(ROOT / 'README.md')
    section = operations.split('## Deploy on Kubernetes with Helm', 1)[1].split('\n## ', 1)[0]

    # then
    assert 'oci://ghcr.io/skopax/charts/skopax' in section
    assert 'FORWARDED_ALLOW_IPS' in section and 'SKOPAX_SECRET_KEY' in section
    assert 'helm upgrade' in section
    assert '(docs/operations.md#deploy-on-kubernetes-with-helm)' in readme
    assert section.isascii()


def test_the_image_workflow_publishes_the_chart_after_the_image_jobs_on_tags_only():
    # given
    image = load_workflow('image.yml')
    job = image['jobs']['chart']
    on = image.get('on', image.get(True))
    script = runs(image, 'chart')

    # then
    assert on == {'push': {'tags': ['v*']}}
    assert 'if' not in job
    assert set(job['needs']) == {'version', 'promote'}
    assert job['permissions'] == CHART_PERMISSIONS
    assert image['permissions'] == {}
    assert 'helm push' in script and 'oci://ghcr.io/$OWNER/charts' in script
    assert 'helm package' in script
    assert 'password-stdin' in script and 'pull_request' not in json.dumps(image)
    assert job['env']['VERSION'] == '${{ needs.version.outputs.version }}'


def test_the_workflows_install_helm_from_one_pinned_checksummed_archive():
    # given
    image = load_workflow('image.yml')
    ci = load_workflow('ci.yml')
    pins = {}

    # then
    for name, doc, job in (('image.yml', image, 'chart'), ('ci.yml', ci, 'chart')):
        env = doc['jobs'][job]['env']
        script = runs(doc, job)
        pins[name] = (env['HELM_VERSION'], env['HELM_SHA256'])
        assert HELM_VERSION.fullmatch(env['HELM_VERSION']) and HELM_SHA256.fullmatch(env['HELM_SHA256'])
        assert HELM_URL in script
        assert 'sha256sum --check --strict' in script
        assert script.find('sha256sum --check') < script.find('tar -xzf')
        assert not re.search(r'\|\s*(?:sudo\s+)?(?:ba|z)?sh\b', script)
        assert len(re.findall(r'\b(?:curl|wget)\b', script)) == 1
        assert [u for u in re.findall(r'https?://[^\s"]+', script) if 'example.com' not in u] == [HELM_URL]
    assert pins['image.yml'] == pins['ci.yml']


def test_the_chart_job_checks_the_chart_version_against_the_tag_before_it_pushes():
    # given
    script = runs(load_workflow('image.yml'), 'chart')

    # then
    assert 'Chart.yaml' in script
    assert script.find('Chart.yaml') < script.find('helm push')
    assert script.find('helm package') < script.find('helm push')
    assert script.find('helm registry login') < script.find('helm push')


def test_a_failed_chart_push_prints_what_helm_said_and_is_tried_again():
    # given
    push = [s for s in steps(load_workflow('image.yml'), 'chart') if s.get('id') == 'push'][0]['run']

    # then
    assert 'if out="$(helm push' in push
    assert push.find('helm push') < push.find("printf '%s\\n' \"$out\"")
    assert 'for attempt in 1 2 3' in push
    assert 'sleep' in push


def test_the_chart_attestation_has_docker_credentials_for_ghcr_before_it_runs():
    # given
    image = load_workflow('image.yml')
    found = steps(image, 'chart')

    # when
    login = [n for n, s in enumerate(found) if s.get('uses', '').startswith('docker/login-action@') and s.get('with', {}).get('registry') == 'ghcr.io']
    attest = [n for n, s in enumerate(found) if s.get('uses', '').startswith('actions/attest-build-provenance@')]

    # then
    assert login and attest and login[0] < attest[0]
    assert found[login[0]]['with']['password'] == '${{ github.token }}'


def test_the_chart_is_attested_the_way_the_image_is_and_every_action_is_pinned():
    # given
    image = load_workflow('image.yml')
    attest = [s for s in steps(image, 'chart') if s.get('uses', '').startswith('actions/attest-build-provenance@')]
    used = [s['uses'] for s in steps(image, 'chart') if 'uses' in s]

    # then
    assert len(attest) == 1
    assert attest[0]['if'] == 'github.event.repository.private == false'
    assert attest[0]['with']['subject-digest'] == '${{ steps.push.outputs.digest }}'
    assert attest[0]['with']['push-to-registry'] is True and attest[0]['with']['create-storage-record'] is False
    assert used and all(PINNED.fullmatch(u) for u in used)
    assert steps(image, 'chart')[0]['uses'].startswith('actions/checkout@')
    assert steps(image, 'chart')[0]['with']['persist-credentials'] is False


def test_release_candidates_push_the_chart_with_the_image_rule():
    # given
    image = load_workflow('image.yml')
    job = image['jobs']['chart']

    # then
    assert not any('rc' in str(s.get('if', '')) for s in job['steps'])
    assert 'latest' not in json.dumps(job)
    assert 'helm push' in runs(image, 'chart')


def test_the_ci_chart_job_lints_and_renders_with_read_only_permissions_and_checks_the_guards():
    # given
    ci = load_workflow('ci.yml')
    job = ci['jobs']['chart']
    script = runs(ci, 'chart')

    # then
    assert job['permissions'] == {'contents': 'read'}
    assert 'helm lint charts/skopax --strict' in script
    assert 'helm template' in script
    for name in EXAMPLE_FILES:
        assert f'examples/k8s/helm/{name}' in script
    assert 'if out="$(helm template' in script and script.count('grep -F') >= 5
    assert steps(ci, 'chart')[0]['with']['persist-credentials'] is False
    assert 'secrets.' not in json.dumps(job)


def test_every_workflow_comment_and_non_ascii_check_still_holds_for_the_chart_jobs():
    # given
    texts = {p.name: read(p) for p in WORKFLOWS.glob('*.yml')}

    # then
    assert {name: yaml_comment_lines(text) for name, text in texts.items() if yaml_comment_lines(text)} == {}
    assert [name for name, text in texts.items() if not text.isascii()] == []
