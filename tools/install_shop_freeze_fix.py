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

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('shops',nargs='+'); parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    helper=(Path(__file__).resolve().parent.parent/'shopbot'/'freeze_check.py').read_text(encoding='utf-8')
    plans=[]
    for directory in args.shops:
        target=Path(directory).resolve()/'shopbot'/'session_flow.py'
        result=patched(target.read_text(encoding='utf-8-sig'))
        plans.append((target,result))
    for target,result in plans:
        if not args.check:
            backup=target.with_name('session_flow.py.freeze-backup-'+datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f'))
            shutil.copy2(target,backup)
            for destination,content in ((target.with_name('freeze_check.py'),helper),(target,result)):
                temporary=destination.with_name(destination.name+'.freeze-tmp')
                try:
                    temporary.write_text(content,encoding='utf-8')
                    temporary.replace(destination)
                finally: temporary.unlink(missing_ok=True)
        print(('CHECK OK: ' if args.check else 'PATCHED: ')+str(target))

if __name__=='__main__': main()
