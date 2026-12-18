"""Render each building of the vector map (art/vector.html) alone on magenta, as a shape guide for the image model.
Writes art/guides/<name>.png and art/guides/meta.json (scale F, anchor ax/ay of the footprint centre, bbox)."""
import base64, json, pathlib, re, subprocess

ART = pathlib.Path(__file__).resolve().parent
src = (ART / "vector.html").read_text()

def rep(a, b):
    global src
    assert src.count(a) == 1, a
    src = src.replace(a, b)

rep("function add(key,draw,b){items.push({key:key,draw:draw,b:b||null});}",
    "let GROUP=null;function add(key,draw,b){items.push({key:key,draw:draw,b:b||null,g:GROUP});}")
rep("const x=8.0,y=7.9,s=1.5,L=DARKWOOD;", "const x=8.0,y=7.9,s=1.5,L=DARKWOOD;GROUP='tower';")
rep("const x=15.45,y=4.35,s=1.7;", "const x=15.45,y=4.35,s=1.7;GROUP='clock';")
rep("const x=15.2,y=21.4,w=5.5;", "const x=15.2,y=21.4,w=5.5;GROUP='gate';")
rep("add(16.2+23.5,function(t){sprite(", "GROUP=null;add(16.2+23.5,function(t){sprite(")

EXPORT = r"""
;(function(){
  const N=1024,res={};
  function measure(g){
    const d=g.getImageData(0,0,N,N).data;let x0=N,y0=N,x1=-1,y1=-1;
    for(let y=0;y<N;y++)for(let x=0;x<N;x++){const i=(y*N+x)*4;if(!(d[i]>250&&d[i+1]<5&&d[i+2]>250)){if(x<x0)x0=x;if(x>x1)x1=x;if(y<y0)y0=y;if(y>y1)y1=y;}}
    return [x0,y0,x1+1,y1+1];
  }
  function shot(name,cx,cy,paint){
    const c=document.createElement('canvas');c.width=N;c.height=N;const g=c.getContext('2d',{willReadFrequently:true});
    const keep=[ctx,OX,OY,LT];let F=4,ax=N/2,ay=N/2,bb;
    for(let pass=0;pass<3;pass++){
      g.setTransform(1,0,0,1,0,0);g.fillStyle='#ff00ff';g.fillRect(0,0,N,N);
      g.setTransform(F,0,0,F,ax,ay);
      ctx=g;LT=null;OX=-(cx-cy)*U;OY=-(cx+cy)*V;
      paint();
      bb=measure(g);
      if(pass===0){F=Math.round(F*700/Math.max(bb[2]-bb[0],bb[3]-bb[1])*100)/100;}
      if(pass===1){ax+=Math.round(N/2-(bb[0]+bb[2])/2);ay+=Math.round(N/2-(bb[1]+bb[3])/2);}
    }
    ctx=keep[0];OX=keep[1];OY=keep[2];LT=keep[3];
    res[name]={F:F,ax:ax,ay:ay,bb:bb,png:c.toDataURL('image/png')};
  }
  [].concat.apply([],['barracks','house','keep','warehouse','gatepost','workshop'].map(function(k){return ['pager','chat','scale','silent'].map(function(r){return [k,r];});})).forEach(function(q){
    const tp=T[q[0]];
    shot(q[0]+'-'+q[1],tp.w/2,tp.d/2,function(){const sv=circle;circle=function(){};tp.draw({x:0,y:0,route:q[1],ph:0},2);circle=sv;});
  });
  function group(n){return function(){const sv=guard;guard=function(){};items.filter(function(i){return i.g===n;}).forEach(function(i){i.draw(2);});guard=sv;};}
  shot('clock',16.3,5.2,group('clock'));
  shot('tower',8.75,8.65,group('tower'));
  shot('gate',17.95,21.75,group('gate'));
  shot('tree',0,0,function(){
    const p=P(0,0,0),s=1;
    ctx.fillStyle='#6b4a2b';ctx.fillRect(p[0]-1.5,p[1]-8*s,3,8*s);
    face([[p[0]-10*s,p[1]-6*s],[p[0]+10*s,p[1]-6*s],[p[0],p[1]-23*s]],'#2e7b4c');
    face([[p[0]-7.5*s,p[1]-15*s],[p[0]+7.5*s,p[1]-15*s],[p[0],p[1]-31*s]],'#3c9460');
  });
  shot('mountain',0,0,function(){
    const p=P(0,0,0);
    face([[p[0]-20,p[1]+2],[p[0]-4,p[1]-30],[p[0]+10,p[1]+2]],'#8d949c');
    face([[p[0]-4,p[1]-30],[p[0]+10,p[1]+2],[p[0]+1,p[1]+2]],'#6f767e');
    face([[p[0]-8,p[1]-22],[p[0]-4,p[1]-30],[p[0]-.5,p[1]-22],[p[0]-3,p[1]-24],[p[0]-5.5,p[1]-21]],'#f2f4f6');
    face([[p[0]+2,p[1]+4],[p[0]+14,p[1]-18],[p[0]+24,p[1]+4]],'#9aa1a9');
    face([[p[0]+14,p[1]-18],[p[0]+24,p[1]+4],[p[0]+17,p[1]+4]],'#7b828a');
  });

  const CAB=['#e3bd5b','#c9a24a','#a8842f'],BED=['#9aa3ad','#767f89','#59616a'],TYRE=['#2b2f34','#1d2024','#141619'],BOX=['#8a9463','#687048','#4d5335'],SKIN=['#f0c39a','#d9a880','#bf8f68'];
  /* units are drawn at their on-map size; se = heading down-right (+x), ne = heading up-right (-y), the other two headings are mirrors */
  function truck(ne,full){return function(){
    if(ne){prism(-.4,-.6,.8,.3,0,4,TYRE);prism(-.4,.45,.8,.3,0,4,TYRE);prism(-.35,-.85,.7,.6,4,13,CAB);prism(-.35,-.25,.7,1.15,4,7,BED);if(full){prism(-.28,-.17,.56,.45,11,7,BOX);prism(-.28,.33,.56,.45,11,7,BOX);}}
    else{prism(-.75,-.4,.3,.8,0,4,TYRE);prism(.25,-.4,.3,.8,0,4,TYRE);prism(-.9,-.35,1.15,.7,4,7,BED);if(full){prism(-.82,-.28,.45,.56,11,7,BOX);prism(-.32,-.28,.45,.56,11,7,BOX);}prism(.25,-.35,.6,.7,4,13,CAB);}
  };}
  function man(c){return function(){prism(-.13,-.13,.26,.26,0,17,[c,c,c]);prism(-.1,-.1,.2,.2,17,6,SKIN);};}
  ['se','ne'].forEach(function(v){
    shot('truck-full-'+v,0,0,truck(v==='ne',true));shot('truck-empty-'+v,0,0,truck(v==='ne',false));
    [['worker','#e8862e'],['visitor','#b9c0c8'],['courier','#3f6fb5'],['tech','#eef2f5'],['logger','#4f7d3a']].forEach(function(q){shot(q[0]+'-'+v,0,0,man(q[1]));});
  });
  shot('guard',0,0,man('#2c4a75'));
  /* the monster at the walls: lower and broader than a person */
  ['se','ne'].forEach(function(v){shot('monster-'+v,0,0,function(){prism(-.24,-.24,.48,.48,0,13,['#2f5d50','#2f5d50','#2f5d50']);});});
  /* command centre: broad base, raised control deck, mast; issue crates share one shape */
  shot('command',0,0,function(){prism(-1.7,-1.7,3.4,3.4,0,22,BED);prism(-1.1,-1.1,2.2,2.2,22,18,CAB);prism(-.15,-.15,.3,.3,40,30,TYRE);});
  ['error','warning','info'].forEach(function(l){shot('crate-'+l,0,0,function(){prism(-.45,-.45,.9,.9,0,15,BOX);});});
  shot('dropship',0,0,function(){prism(-1.3,-.8,2.6,1.6,0,16,BED);prism(-.6,-.5,1.2,1,16,8,CAB);prism(-1.6,-1.1,.6,.6,2,10,TYRE);prism(1,-1.1,.6,.6,2,10,TYRE);prism(-1.6,.5,.6,.6,2,10,TYRE);prism(1,.5,.6,.6,2,10,TYRE);});
  const s=document.createElement('script');s.type='application/json';s.id='guides';s.textContent=JSON.stringify(res);document.body.appendChild(s);
})();
"""
rep("else requestAnimationFrame(draw);\n})();", "else requestAnimationFrame(draw);\n" + EXPORT + "\n})();")

tmp = ART / "guides" / "_export.html"
tmp.write_text(src)
dom = subprocess.run(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--headless=new", "--disable-gpu",
                      "--virtual-time-budget=4000", "--dump-dom", tmp.as_uri()], capture_output=True, text=True).stdout
tmp.unlink()
m = re.search(r'<script type="application/json" id="guides">(.*?)</script>', dom, re.S)
assert m, "export block missing: the page script failed"
res = json.loads(m.group(1))
assert len(res) == 51, sorted(res)
for name, r in res.items():
    (ART / "guides" / f"{name}.png").write_bytes(base64.b64decode(r.pop("png").split(",", 1)[1]))
    print(f"{name:16} F={r['F']:<6} anchor=({r['ax']},{r['ay']}) bbox={r['bb']}")
(ART / "guides" / "meta.json").write_text(json.dumps(res, indent=1))
