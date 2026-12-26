"""Patch only freeze checking in existing shops; keep entry points/config/data intact."""
import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil

METHODS={'_verify_account_alive_once','_verify_session_file_alive_once'}

def matches(node, expression):
    return ast.dump(node) == ast.dump(ast.parse(expression, mode='eval').body)

class Returns(ast.NodeTransformer):
    def visit_Return(self,node):
        if isinstance(node.value,ast.Call) and isinstance(node.value.func,ast.Name) and node.value.func.id=='finish_check': return node
        node.value=ast.Call(func=ast.Name(id='finish_check',ctx=ast.Load()),args=[node.value,
            ast.Call(func=ast.Attribute(value=ast.Call(func=ast.Name(id='locals',ctx=ast.Load()),args=[],keywords=[]),attr='get',ctx=ast.Load()),args=[ast.Constant('me')],keywords=[])],keywords=[])
        return node


class RemoveRedundantAuthorizationCheck(ast.NodeTransformer):
    def __init__(self, keep_workout):
        self.keep_workout = keep_workout

    def visit_If(self, node):
        if matches(node.test, 'not await self._run_once(client.is_user_authorized())'):
            if not self.keep_workout:
                return None
            node.test = ast.parse(
                "proxy_scope == 'workout' and not await self._run_once(client.is_user_authorized())",
                mode='eval',
            ).body
            return node
        return self.generic_visit(node)

def patched(source):
    tree=ast.parse(source); lines=source.splitlines(keepends=True); replacements=[]
    delegates = {
        '_is_frozen_rpc_error': ('is_frozen_rpc_error', 'exc'),
        'format_freeze_error': ('freeze_error', 'result'),
    }
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in delegates:
            helper, param = delegates[node.name]
            if [a.arg for a in node.args.args] != [param]:
                raise ValueError(f'Unsupported signature for {node.name}')
            node.body = ast.parse(f'from .freeze_check import {helper}\nreturn {helper}({param})').body
            replacements.append((node.lineno - 1, node.end_lineno, ast.unparse(node) + '\n'))
    manager=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='ShopSessionManager')
    names={n.name for n in manager.body if isinstance(n,ast.AsyncFunctionDef)}
    if not METHODS.union({'_check_account_freeze_status'}).issubset(names):
        raise ValueError('Unsupported ShopSessionManager version')
    for method in manager.body:
        if not isinstance(method,ast.AsyncFunctionDef): continue
        if method.name=='_check_account_freeze_status':
            method.body=ast.parse('from .freeze_check import check_freeze\nreturn await check_freeze(self, client)').body
        elif method.name in METHODS:
            if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and
                   n.func.attr == 'get_me' for n in ast.walk(method)):
                RemoveRedundantAuthorizationCheck(
                    method.name == '_verify_session_file_alive_once' and
                    any(a.arg == 'proxy_scope' for a in method.args.kwonlyargs + method.args.args)
                ).visit(method)
            Returns().visit(method)
            if not any(isinstance(n,ast.ImportFrom) and n.module=='freeze_check' for n in method.body):
                method.body.insert(0,ast.ImportFrom(module='freeze_check',names=[ast.alias(name='finish_check')],level=1))
        else: continue
        ast.fix_missing_locations(method)
        rendered='\n'.join('    '+line if line else '' for line in ast.unparse(method).splitlines())+'\n'
        replacements.append((method.lineno-1,method.end_lineno,rendered))
    for start,end,value in sorted(replacements,reverse=True): lines[start:end]=[value]
    result=''.join(lines); compile(result,'session_flow.py','exec')
    return result

class PreserveFiles(ast.NodeTransformer):
    def visit_Await(self,node):
        if isinstance(node.value,ast.Call) and isinstance(node.value.func,ast.Name) and node.value.func.id=='remove_product_files_without_logout':
            return ast.Tuple(elts=[ast.Constant('verification_files_preserved'),ast.Constant(0),ast.Constant(0)],ctx=ast.Load())
        return self.generic_visit(node)

def patched_app(source, current_app=None):
    tree=ast.parse(source); lines=source.splitlines(keepends=True); replacements=[]
    methods={n.name:n for n in tree.body if isinstance(n,ast.AsyncFunctionDef)}
    if not {'admin_scan_start','mark_product_dead_after_failed_check'}.issubset(methods):
        raise ValueError('Unsupported shop app.py: safety hooks not found')
    scan=methods['admin_scan_start']
    scan.body=ast.parse('''from .shop_scan import run_deep_scan
await run_deep_scan(globals(), query, state)
''').body
    cleanup=methods['mark_product_dead_after_failed_check']
    PreserveFiles().visit(cleanup)
    for node in ast.walk(cleanup):
        if not isinstance(node, ast.Await):
            continue
        if matches(node, "await update_product_status(product_id, 'dead')"):
            if not any(isinstance(n, ast.ImportFrom) and n.module == 'db' and
                       any(a.name == 'get_db_conn' and not a.asname for a in n.names) for n in tree.body):
                raise ValueError('Missing get_db_conn for conditional status update')
            cleanup.body.insert(0, ast.parse('from .shop_scan import mark_dead_if_unchanged').body[0])
            node.value = ast.parse('mark_dead_if_unchanged(get_db_conn, product)', mode='eval').body
    if not any(isinstance(n, ast.Await) and matches(n, 'await mark_dead_if_unchanged(get_db_conn, product)')
               for n in ast.walk(cleanup)):
        # Some deployed versions use a different DB helper or inline the update.
        # Replace the whole handler body so no unguarded write survives.
        parameters = [arg.arg for arg in cleanup.args.args]
        has_db_connection = any(
            isinstance(node, ast.ImportFrom) and node.module == 'db'
            and any(alias.name == 'get_db_conn' and not alias.asname for alias in node.names)
            for node in tree.body
        )
        has_phone_formatter = any(
            isinstance(node, ast.FunctionDef) and node.name == 'mask_phone'
            or isinstance(node, ast.ImportFrom)
            and any(alias.name == 'mask_phone' and not alias.asname for alias in node.names)
            for node in tree.body
        )
        if (current_app is None or parameters != ['product', 'error', 'context']
                or not has_db_connection or 'notify_dead_product_to_admins' not in methods
                or not has_phone_formatter):
            raise ValueError('Unsupported status update in mark_product_dead_after_failed_check')
        verified = next(node for node in ast.parse(current_app).body
                        if isinstance(node, ast.AsyncFunctionDef) and node.name == cleanup.name)
        cleanup.body = verified.body
    # Only change the summary counter. Leave archive cleanup and its inputs untouched.
    summary = methods.get('validate_resell_storage_accounts')
    if summary:
        for node in summary.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and
                    isinstance(node.targets[0], ast.Name) and node.targets[0].id == 'invalid' and
                    matches(node.value, "sum(1 for item in results if item.get('status') in {'invalid', 'frozen'})")):
                replacements.append((node.lineno-1, node.end_lineno,
                                     "    invalid = sum(1 for item in results if item.get('status') == 'invalid')\n"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == 'dead_product_reason':
            for branch in node.body:
                if (isinstance(branch, ast.If) and branch.lineno == branch.test.end_lineno and
                        matches(branch.test, "'frozen' in text or 'заморож' in text")):
                    replacements.append((branch.lineno-1, branch.lineno,
                                         '    if text.startswith("аккаунт заморожен telegram"):\n'))
    for node in (scan,cleanup):
        start=min([node.lineno]+[d.lineno for d in node.decorator_list])-1
        ast.fix_missing_locations(node)
        replacements.append((start,node.end_lineno,ast.unparse(node)+'\n'))
    for start,end,text in sorted(replacements,reverse=True): lines[start:end]=[text]
    result=''.join(lines).replace(
        'Введите задержку между товарами в секундах.',
        'Введите задержку между группами проверок в секундах.',
    ).replace(
        'Бот будет по очереди подключаться к сеccuям товаров.',
        'Бот будет подключаться к сессиям до трёх товаров одновременно.',
    )
    compile(result,'app.py','exec')
    return result

def patched_proxy(source,kind):
    tree=ast.parse(source); lines=source.splitlines(keepends=True); replacements=[]; found=set()
    targets={'utils':{'build_telegram_client','check_proxy_connectivity','telegram_client_proxy_kwargs'},
             'refresher':{'_build_client','_opentele_client_options'},'app':{'_save_product_tdata_once'}}[kind]
    for node in ast.walk(tree):
        if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) or node.name not in targets: continue
        found.add(node.name)
        marker=any(isinstance(n,ast.ImportFrom) and n.module=='proxy_policy' for n in node.body)
        if kind=='utils' and not marker:
            prefix=ast.parse('from .proxy_policy import require_proxy\nproxy_settings = require_proxy(proxy_settings)').body
            node.body=prefix+node.body
        elif kind=='refresher' and not marker:
            node.body.insert(0,ast.ImportFrom(module='proxy_policy',level=2,names=[ast.alias(name='require_proxy')]))
            for index,statement in enumerate(node.body):
                if isinstance(statement,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='proxy_settings' for t in statement.targets):
                    node.body.insert(index+1,ast.parse('proxy_settings = require_proxy(proxy_settings)').body[0]); break
            else: raise ValueError('Unsupported proxy assignment in refresher')
        elif kind=='app':
            if not any(isinstance(n,ast.ImportFrom) and n.module=='proxy_utils' for n in node.body):
                node.body.insert(0,ast.ImportFrom(module='proxy_utils',level=1,names=[ast.alias(name='telegram_client_proxy_kwargs')]))
            for call in ast.walk(node):
                if isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id=='OpenTeleClient':
                    if not any(k.arg is None and isinstance(k.value,ast.Call) and isinstance(k.value.func,ast.Name) and k.value.func.id=='telegram_client_proxy_kwargs' for k in call.keywords):
                        call.keywords.append(ast.keyword(arg=None,value=ast.parse('telegram_client_proxy_kwargs(load_global_proxy())',mode='eval').body))
        start=min([node.lineno]+[d.lineno for d in node.decorator_list])-1
        end=node.end_lineno
        ast.fix_missing_locations(node)
        indent='    ' if kind=='refresher' else ''
        text='\n'.join(indent+line if line else '' for line in ast.unparse(node).splitlines())+'\n'
        replacements.append((start,end,text))
    if found!=targets: raise ValueError('Unsupported proxy hooks: '+str(targets-found))
    for start,end,text in sorted(replacements,reverse=True): lines[start:end]=[text]
    result=''.join(lines); compile(result,'proxy-patch','exec'); return result

def patched_session_storage(flow_source, metadata_source, current_flow, current_metadata):
    """Install the SQLite copy routines without replacing local client profiles."""
    def find_method(source):
        manager = next(node for node in ast.parse(source).body
                       if isinstance(node, ast.ClassDef) and node.name == 'ShopSessionManager')
        return next(node for node in manager.body
                    if isinstance(node, ast.AsyncFunctionDef) and node.name == 'finalize_product_session')

    original = find_method(flow_source)
    replacement = find_method(current_flow)
    if ast.dump(original.args) != ast.dump(replacement.args):
        raise ValueError('Unsupported signature for finalize_product_session')
    lines = flow_source.splitlines(keepends=True)
    current_lines = current_flow.splitlines(keepends=True)
    lines[original.lineno - 1:original.end_lineno] = current_lines[replacement.lineno - 1:replacement.end_lineno]
    flow_source = ''.join(lines)

    existing = {node.name for node in ast.parse(metadata_source).body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    helpers = [node for node in ast.parse(current_metadata).body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name in {'snapshot_session', 'snapshot_session_database'} - existing]
    if helpers:
        metadata_source = (metadata_source.rstrip() + '\n\nimport asyncio\nimport time\n'
                           'import sqlite3\nfrom contextlib import closing\nfrom pathlib import Path\n\n'
                           + '\n\n'.join(ast.unparse(node) for node in helpers) + '\n')
    compile(flow_source, 'session_flow.py', 'exec')
    compile(metadata_source, 'session_metadata.py', 'exec')
    return flow_source, metadata_source


def patched_upload_cleanup(source, current_app):
    def locate(text, patched):
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.If) or not matches(node.test, 'not uploaded_session_path'):
                continue
            first = node.body[0]
            if patched and isinstance(first, ast.Try):
                first = first.body[0]
            if isinstance(first, ast.Assign) and matches(
                    first.value, 'await session_manager.finalize_product_session(admin_id, product_id)'):
                return node
        raise ValueError('Unsupported single upload finalization block')

    original = locate(source, patched=True)
    if isinstance(original.body[0], ast.Try):
        return source
    replacement = locate(current_app, patched=True).body[0]
    if not isinstance(replacement, ast.Try):
        raise ValueError('Missing upload cleanup in the source project')
    lines = source.splitlines(keepends=True)
    start = original.body[0]
    indent = ' ' * start.col_offset
    lines[start.lineno - 1:start.end_lineno] = [
        ''.join(indent + line + '\n' for line in ast.unparse(replacement).splitlines())
    ]
    result = ''.join(lines)
    compile(result, 'app.py', 'exec')
    return result


def patched_metadata_lookup(source, current_app):
    names = {'metadata_lookup_put', 'find_metadata_for_session'}
    current = {node.name: node for node in ast.parse(current_app).body
               if isinstance(node, ast.FunctionDef) and node.name in names}
    existing = [node for node in ast.parse(source).body
                if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in existing} != names:
        raise ValueError('Unsupported ZIP metadata lookup')
    lines = source.splitlines(keepends=True)
    current_lines = current_app.splitlines(keepends=True)
    for node in reversed(existing):
        updated = current[node.name]
        if ast.dump(node.args) != ast.dump(updated.args):
            raise ValueError(f'Unsupported signature for {node.name}')
        lines[node.lineno - 1:node.end_lineno] = current_lines[updated.lineno - 1:updated.end_lineno]
    result = ''.join(lines)
    compile(result, 'app.py', 'exec')
    return result


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('shops',nargs='+'); parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    helper=(Path(__file__).resolve().parent.parent/'shopbot'/'freeze_check.py').read_text(encoding='utf-8')
    scanner=(Path(__file__).resolve().parent.parent/'shopbot'/'shop_scan.py').read_text(encoding='utf-8')
    policy=(Path(__file__).resolve().parent.parent/'shopbot'/'proxy_policy.py').read_text(encoding='utf-8')
    source_dir = Path(__file__).resolve().parent.parent / 'shopbot'
    current_flow = (source_dir / 'session_flow.py').read_text(encoding='utf-8')
    current_metadata = (source_dir / 'session_metadata.py').read_text(encoding='utf-8')
    current_app = (source_dir / 'app.py').read_text(encoding='utf-8')
    plans=[]
    for directory in args.shops:
        target=Path(directory).resolve()/'shopbot'/'session_flow.py'
        result=patched(target.read_text(encoding='utf-8-sig'))
        metadata = target.with_name('session_metadata.py')
        original_metadata = metadata.read_text(encoding='utf-8-sig')
        result, updated_metadata = patched_session_storage(result, original_metadata, current_flow, current_metadata)
        if updated_metadata != original_metadata:
            plans.append((metadata, updated_metadata))
        plans.append((target,result))
        app=target.with_name('app.py')
        try:
            app_source = patched_app(app.read_text(encoding='utf-8-sig'), current_app)
            app_source = patched_metadata_lookup(app_source, current_app)
            plans.append((app, patched_proxy(patched_upload_cleanup(app_source, current_app), 'app')))
        except ValueError as exc:
            parser.error(f'{app}: {exc}')
        for path,kind in ((target.with_name('proxy_utils.py'),'utils'),(target.parent/'resell'/'refresher.py','refresher')):
            plans.append((path,patched_proxy(path.read_text(encoding='utf-8-sig'),kind)))
    for target,result in plans:
        if not args.check:
            backup=target.with_name(target.name+'.freeze-backup-'+datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f'))
            shutil.copy2(target,backup)
            outputs=[(target,result)]
            if target.name=='session_flow.py':
                outputs.insert(0,(target.with_name('freeze_check.py'),helper))
                outputs.insert(0,(target.with_name('shop_scan.py'),scanner))
                outputs.insert(0,(target.with_name('proxy_policy.py'),policy))
            for destination,content in outputs:
                temporary=destination.with_name(destination.name+'.freeze-tmp')
                try:
                    temporary.write_text(content,encoding='utf-8')
                    temporary.replace(destination)
                finally: temporary.unlink(missing_ok=True)
        print(('CHECK OK: ' if args.check else 'PATCHED: ')+str(target))

if __name__=='__main__': main()
