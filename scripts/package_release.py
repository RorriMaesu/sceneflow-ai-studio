"""Package application source and built UI, never private data or model files."""
import argparse,json,re,sys,zipfile
from pathlib import Path

def release_version(root):
    found=re.search(r"^VERSION = ['\"]([^'\"]+)",(Path(root)/'backend/studio/config.py').read_text(encoding='utf-8'),re.M)
    if not found or not re.fullmatch(r'\d+\.\d+\.\d+',found[1]):raise ValueError('A numbered application version is required.')
    return found[1]

def package(root,output,helper=None):
    root=Path(root).resolve();sys.path.insert(0,str(root/'backend'))
    from update_package import allowed,digest,validate
    version=release_version(root)
    frontend=root/'frontend'
    frontend_version=json.loads((frontend/'package.json').read_text(encoding='utf-8'))['version']
    lock=json.loads((frontend/'package-lock.json').read_text(encoding='utf-8'))
    if (frontend_version,lock.get('version'),lock.get('packages',{}).get('',{}).get('version'))!=(version,version,version):
        raise ValueError('The Windows app and browser interface must use the same release version.')
    helper=Path(helper).resolve() if helper else root/'SceneFlowSetup.exe'
    if not (root/'frontend/dist/index.html').is_file() or not helper.is_file():raise ValueError('Build the interface and Windows setup helper before packaging.')
    paths=[]
    for base in ['backend','frontend/src','frontend/dist','frontend/public','docs','scripts']:
        paths.extend(p for p in (root/base).rglob('*') if p.is_file() and allowed(p.relative_to(root).as_posix()))
    paths.extend(p for p in root.iterdir() if p.is_file() and allowed(p.name) and p.name!='release-manifest.json')
    paths.extend(p for p in (root/'frontend').iterdir() if p.is_file() and allowed(p.relative_to(root).as_posix()))
    files={p.relative_to(root).as_posix():p for p in paths}
    files['SceneFlowSetup.exe']=helper
    for p in (root/'frontend/dist').rglob('*'):
        if p.is_file() and p.relative_to(root).as_posix() not in files:
            raise ValueError('The installed interface would be missing '+p.relative_to(root).as_posix())
    public=root/'frontend/public'
    for source in public.rglob('*'):
        if source.is_file():
            built=root/'frontend/dist'/source.relative_to(public)
            if not built.is_file() or digest(source)!=digest(built):
                raise ValueError('Rebuild the interface to include the current '+source.relative_to(public).as_posix())
    files=dict(sorted(files.items()))
    manifest={'schema':1,'version':version,'files':[{'path':name,'bytes':p.stat().st_size,'sha256':digest(p)} for name,p in files.items()]}
    output=Path(output);output.mkdir(parents=True,exist_ok=True);archive=output/('SceneFlow-'+version+'-Windows.zip')
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=7) as out:
        for name,path in files.items():out.write(path,name)
        out.writestr('release-manifest.json',json.dumps(manifest,indent=2))
    checksum=digest(archive);archive.with_name(archive.name+'.sha256').write_text(checksum+'  '+archive.name+'\n',encoding='ascii')
    return {'file':str(archive),'bytes':archive.stat().st_size,'sha256':checksum,'files':len(files)}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();print(json.dumps(package(args.root,args.output)))
