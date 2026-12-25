"""Patch only freeze checking in existing shops; keep entry points/config/data intact."""
import argparse
import ast
from datetime import datetime, timezone
from pathlib import Path
import shutil

METHODS={'_verify_account_alive_once','_verify_session_file_alive_once'}

class Returns(ast.NodeTransformer):
    def visit_Return(self,node):
        if isinstance(node.value,ast.Call) and isinstance(node.value.func,ast.Name) and node.value.func.id=='finish_check': return node
        node.value=ast.Call(func=ast.Name(id='finish_check',ctx=ast.Load()),args=[node.value,
            ast.Call(func=ast.Attribute(value=ast.Call(func=ast.Name(id='locals',ctx=ast.Load()),args=[],keywords=[]),attr='get',ctx=ast.Load()),args=[ast.Constant('me')],keywords=[])],keywords=[])
        return node

def patched(source):
    tree=ast.parse(source); lines=source.splitlines(keepends=True); replacements=[]
    manager=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='ShopSessionManager')
    names={n.name for n in manager.body if isinstance(n,ast.AsyncFunctionDef)}
    if not METHODS.union({'_check_account_freeze_status'}).issubset(names):
        raise ValueError('Unsupported ShopSessionManager version')
    for method in manager.body:
        if not isinstance(method,ast.AsyncFunctionDef): continue
        if method.name=='_check_account_freeze_status':
            method.body=ast.parse('from .freeze_check import check_freeze\nreturn await check_freeze(self, client)').body
        elif method.name in METHODS:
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

def patched_app(source):
    tree=ast.parse(source); lines=source.splitlines(keepends=True); replacements=[]
    methods={n.name:n for n in tree.body if isinstance(n,ast.AsyncFunctionDef)}
    if not {'admin_scan_start','mark_product_dead_after_failed_check'}.issubset(methods):
        raise ValueError('Unsupported shop app.py: safety hooks not found')
    scan=methods['admin_scan_start']
    scan.body=ast.parse('''await ensure_known_user(query)
if not is_admin(query.from_user.id): return
await safe_callback_answer(query, "Глубокая проверка временно отключена.", show_alert=True)
await safe_edit(query.message, "Глубокая проверка временно отключена до выяснения массовых заморозок. Используйте одиночную проверку карточки. Файлы аккаунтов сохраняются.")
''').body
    cleanup=methods['mark_product_dead_after_failed_check']
    PreserveFiles().visit(cleanup)
    for node in (scan,cleanup):
        start=min([node.lineno]+[d.lineno for d in node.decorator_list])-1
        ast.fix_missing_locations(node)
        replacements.append((start,node.end_lineno,ast.unparse(node)+'\n'))
    for start,end,text in sorted(replacements,reverse=True): lines[start:end]=[text]
    result=''.join(lines); compile(result,'app.py','exec'); return result

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('shops',nargs='+'); parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    helper=(Path(__file__).resolve().parent.parent/'shopbot'/'freeze_check.py').read_text(encoding='utf-8')
    plans=[]
    for directory in args.shops:
        target=Path(directory).resolve()/'shopbot'/'session_flow.py'
        result=patched(target.read_text(encoding='utf-8-sig'))
        plans.append((target,result))
        app=target.with_name('app.py')
        plans.append((app,patched_app(app.read_text(encoding='utf-8-sig'))))
    for target,result in plans:
        if not args.check:
            backup=target.with_name(target.name+'.freeze-backup-'+datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f'))
            shutil.copy2(target,backup)
            outputs=[(target,result)]
            if target.name=='session_flow.py': outputs.insert(0,(target.with_name('freeze_check.py'),helper))
            for destination,content in outputs:
                temporary=destination.with_name(destination.name+'.freeze-tmp')
                try:
                    temporary.write_text(content,encoding='utf-8')
                    temporary.replace(destination)
                finally: temporary.unlink(missing_ok=True)
        print(('CHECK OK: ' if args.check else 'PATCHED: ')+str(target))

if __name__=='__main__': main()
