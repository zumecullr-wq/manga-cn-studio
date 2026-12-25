// Both panes display the same point (cx, cy) in page fractions at their center.
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
const middle=()=>({zoom:1,cx:.5,cy:.5});

// Keep integer disc spans and interpolation in sync with tools/retouch.py.
// The layer itself is translucent. Each stamp fully replaces the previous color.
const brushColors={repair:"#ff6559",restore:"#27d8b1"};
const discs=new Map();
function stamp(ctx,size,x,y){
  if(!discs.has(size)){
    const rows=[],offset=size%2?0:.5,start=-Math.floor(size/2);
    for(let dy=start;dy<start+size;dy++){
      const span=Math.sqrt((size/2)**2-(dy+offset)**2);
      const left=Math.ceil(-span-offset);
      rows.push([left,dy,Math.floor(span-offset)+1-left]);
    }
    discs.set(size,rows);
  }
  for(const [dx,dy,width] of discs.get(size))ctx.fillRect(x+dx,y+dy,width,1);
}
function steps(a,b,size){
  return Math.ceil(Math.max(Math.abs(b[0]-a[0]),Math.abs(b[1]-a[1]))/Math.floor(size/4));
}
function segment(ctx,stroke,i){
  const {size,points,mode}=stroke,b=points[i];
  ctx.fillStyle=brushColors[mode];
  if(!i)return stamp(ctx,size,...b);
  const a=points[i-1],n=steps(a,b,size);
  for(let k=1;k<=n;k++)stamp(ctx,size,Math.round(a[0]+(b[0]-a[0])*k/n),Math.round(a[1]+(b[1]-a[1])*k/n));
}

export function createCanvas(ui){
  const {$,state,element,env,toast}=ui;
  const camera=middle();
  const panes=[$("sourcePane"),$("resultPane")];
  let mode="both",draw=false,space=false,gesture=null;
  let brush=null,brushSize=24,picker=null;
  const colorTargets=["text_color","stroke_color","plate_color"];
  const layer=$("brushLayer");
  function surface(){
    const {width,height}=state.page;
    if(layer.width!==width||layer.height!==height){
      layer.width=width;layer.height=height;
    }
    layer.hidden=false;
    return layer.getContext("2d");
  }
  function paintStrokes(){
    const strokes=state.page?.retouch_strokes;
    if(!strokes?.length){
      layer.hidden=true;
      layer.width=layer.height=0;
      return;
    }
    const ctx=surface();
    ctx.clearRect(0,0,layer.width,layer.height);
    for(const stroke of strokes)stroke.points.forEach((_,i)=>segment(ctx,stroke,i));
  }
  function startStroke(e){
    const history=state.page.retouch_strokes||[];
    let count=0,stamps=history.length;
    for(const {points,size} of history){
      count+=points.length;
      for(let i=1;i<points.length;i++)stamps+=steps(points[i-1],points[i],size);
    }
    if(history.length>=512||count>=20000||stamps>=300000){
      toast("本页笔画已达上限，请先撤销或清除部分笔画");return false;
    }
    const stroke={mode:brush,size:brushSize,points:[point(e)]};
    const ctx=surface();
    gesture={type:"stroke",stroke,before:ui.editor.snapshot(),ctx,count:count+1,stamps:stamps+1};
    segment(ctx,stroke,0);
    ui.editor.buttons();
    return true;
  }
  function extendStroke(g,e){
    const p=point(e),points=g.stroke.points,n=steps(points.at(-1),p,g.stroke.size);
    if(!n||g.full)return;
    if(g.count>=20000||g.stamps+n>300000){
      g.full=true;toast("已到本页笔画上限，保留已绘制部分");return;
    }
    g.count++;g.stamps+=n;
    points.push(p);segment(g.ctx,g.stroke,points.length-1);
  }

  function geometry(pane){
    const {page}=state;
    const w=pane.clientWidth,h=pane.clientHeight;
    const scale=Math.min(w/page.width,h/page.height)*camera.zoom;
    const width=page.width*scale,height=page.height*scale;
    return {width,height,x:w/2-camera.cx*width,y:h/2-camera.cy*height};
  }
  function layout(){
    $("zoom").textContent=Math.round(camera.zoom*100)+"%";
    if(!state.page)return;
    panes.forEach((pane,i)=>{
      if(!pane.clientWidth||!pane.clientHeight)return;
      const {x,y,width,height}=geometry(pane);
      Object.assign($(i?"translation":"paper").style,{
        width:width+"px",height:height+"px",transform:"translate("+x+"px,"+y+"px)"
      });
    });
  }
  function fit(){Object.assign(camera,middle());layout()}
  function view(next){
    mode=next;
    $("left").hidden=mode==="result";$("right").hidden=mode==="src";
    for(const b of $("modes").children)b.classList.toggle("active",b.dataset.mode===mode);
    if(mode==="result")drawing(false);
    layout();
  }
  function zoomTo(value,pane,event){
    if(!state.page||gesture)return;
    const zoom=clamp(value,.25,4);
    if(event){
      const rect=pane.getBoundingClientRect(),g=geometry(pane);
      const dx=event.clientX-rect.left-pane.clientWidth/2;
      const dy=event.clientY-rect.top-pane.clientHeight/2;
      // Keep the page coordinate under the pointer invariant as scale changes.
      const ratio=1-camera.zoom/zoom;
      camera.cx=clamp(camera.cx+dx*ratio/g.width,0,1);
      camera.cy=clamp(camera.cy+dy*ratio/g.height,0,1);
    }
    camera.zoom=zoom;layout();
  }
  for(const b of $("modes").children)b.onclick=()=>view(b.dataset.mode);
  $("minus").onclick=()=>zoomTo(camera.zoom-.25);
  $("plus").onclick=()=>zoomTo(camera.zoom+.25);
  $("fit").onclick=$("zoom").onclick=fit;
  const observer=new env.ResizeObserver(layout);
  panes.forEach(p=>observer.observe(p));

  function boxStyle([x,y,r,d]){
    const {width,height}=state.page;
    return {left:100*x/width+"%",top:100*y/height+"%",
            width:100*(r-x)/width+"%",height:100*(d-y)/height+"%"};
  }
  function boxes(){
    const {page,sel}=state;
    $("boxes").replaceChildren();
    const selected=page?.blocks[sel];
    $("highlight").hidden=!selected;
    const rotation=selected?.angle?"rotate("+selected.angle+"deg)":"";
    if(selected){
      const style=$("highlight").style;
      Object.assign(style,boxStyle(selected.bbox));
      if(rotation||style.transform)style.transform=rotation;
    }
    page?.blocks.forEach((b,i)=>{
      const el=element("div","","box"+(i===sel?" selected":""));
      el.dataset.i=i;el.title=b.ja;
      Object.assign(el.style,boxStyle(b.bbox));
      if(i===sel&&rotation)el.style.transform=rotation;
      el.append(element("em",i+1));if(i===sel)el.append(element("i",""));
      $("boxes").append(el);
    });
  }
  function drawing(on,tool=null,color=null){
    if((on||tool||color)&&mode==="result")view("both");
    draw=on;
    brush=tool;
    picker=color;
    for(const id of colorTargets){
      $(id+"_pick").classList.toggle("active",picker===id);
      $(id+"_pick").setAttribute("aria-pressed",String(picker===id));
    }
    $("paper").classList.toggle("picking",!!picker);
    for(const id of ["repair","restore"]){
      $(id).classList.toggle("active",brush===id);
      $(id).setAttribute("aria-pressed",String(brush===id));
    }
    $("paper").classList.toggle("brushing",!!brush);
    $("draw").classList.toggle("active",on);
    $("paper").classList.toggle("draw",on);
  }
  function toggleDraw(){
    if(!state.page||state.busy||gesture)return;
    drawing(!draw);
    if(draw)toast("在原图上拖出文字框");
  }
  $("draw").onclick=toggleDraw;
  function pick(id){
    if(!state.page?.blocks[state.sel]||state.busy||gesture||!colorTargets.includes(id))return;
    drawing(false,null,picker===id?null:id);
    if(picker)toast("点击左侧原图取色 · Esc 退出");
  }
  function sample(e){
    const source=$("source"),rect=$("paper").getBoundingClientRect();
    if(!source.complete||!source.naturalWidth||!rect.width||!rect.height){
      toast("请等待原图加载完成");return;
    }
    const pixel=(v,offset,length,n)=>clamp(Math.floor((v-offset)*n/length),0,n-1);
    const x=pixel(e.clientX,rect.left,rect.width,source.naturalWidth);
    const y=pixel(e.clientY,rect.top,rect.height,source.naturalHeight);
    const swatch=env.document.createElement("canvas");
    swatch.width=swatch.height=1;
    const ctx=swatch.getContext("2d");
    ctx.drawImage(source,x,y,1,1,0,0,1,1);
    const rgb=ctx.getImageData(0,0,1,1).data;
    const value="#"+[...rgb.slice(0,3)].map(v=>v.toString(16).padStart(2,"0")).join("");
    const id=picker;
    drawing(false);
    ui.editor.setStyle(id,value);
    toast("已取色 "+value);
  }
  function toggleBrush(tool){
    if(!state.page||state.busy||gesture)return;
    drawing(false,brush===tool?null:tool);
  }
  $("repair").onclick=()=>toggleBrush("repair");
  $("restore").onclick=()=>toggleBrush("restore");
  $("brushSize").oninput=()=>{
    brushSize=clamp(Math.round(Number($("brushSize").value)||24),4,120);
    $("brushValue").textContent=brushSize+" px";
  };
  function setSpace(value){
    space=value;
    $("boards").classList.toggle("grab",value);
  }
  function point(e){
    const rect=$("paper").getBoundingClientRect(),{width,height}=state.page;
    return [clamp(Math.round((e.clientX-rect.left)*width/rect.width),0,width),
            clamp(Math.round((e.clientY-rect.top)*height/rect.height),0,height)];
  }
  function start(e,pane){
    if(!state.page||state.busy||gesture)return;
    const pan=e.button===1||(space&&e.button===0);
    if(pan){
      const {width,height}=geometry(pane);
      gesture={type:"pan",x:e.clientX,y:e.clientY,...camera,width,height};
      $("boards").classList.add("panning");
    }else if(pane!==panes[0]||e.button!==0||!e.target.closest("#paper")){
      return;
    }else if(picker){
      e.preventDefault();sample(e);return;
    }else if(brush){
      env.document.activeElement?.blur();
      if(!startStroke(e))return;
    }else{
      const el=e.target.closest(".box");
      if(!draw&&!el)return;
      env.document.activeElement?.blur();
      const [x,y]=point(e),blocks=state.page.blocks;
      if(!draw)state.sel=Number(el.dataset.i);
      const before=ui.editor.snapshot();
      if(draw){
        state.sel=blocks.length;
        blocks.push({bbox:[x,y,x,y],ja:"",zh:"",manual:true,direction:"auto",fill:"white",fixed_size:0});
      }
      gesture={type:draw?"new":e.target.tagName==="I"?"size":"move",x,y,before,
               original:[...blocks[state.sel].bbox]};
      ui.editor.inspect();
    }
    e.preventDefault();
    gesture.id=e.pointerId;
    pane.setPointerCapture(e.pointerId);
  }
  function move(e){
    const g=gesture;
    if(!g||g.id!==e.pointerId)return;
    if(g.type==="stroke"){
      const samples=e.getCoalescedEvents?.()||[];
      for(const sample of samples)extendStroke(g,sample);
      extendStroke(g,e);return;
    }
    if(g.type==="pan"){
      camera.cx=clamp(g.cx-(e.clientX-g.x)/g.width,0,1);
      camera.cy=clamp(g.cy-(e.clientY-g.y)/g.height,0,1);
      layout();return;
    }
    const [x,y]=point(e),[a,b,c,d]=g.original,w=c-a,h=d-b;
    const {page,sel}=state,block=page.blocks[sel];
    if(g.type==="new")block.bbox=[Math.min(x,a),Math.min(y,b),Math.max(x,a),Math.max(y,b)];
    else if(g.type==="size"){
      // A rotated handle is offset from the actual bottom-right corner.
      const r=block.angle?c+x-g.x:x,dest=block.angle?d+y-g.y:y;
      block.bbox=[a,b,clamp(r,a+4,page.width),clamp(dest,b+4,page.height)];
    }
    else{
      const l=clamp(a+x-g.x,0,page.width-w),t=clamp(b+y-g.y,0,page.height-h);
      block.bbox=[l,t,l+w,t+h];
    }
    boxes();
  }
  function finish(e,cancel=false){
    const g=gesture;
    if(!g||(e&&e.pointerId!==g.id))return;
    gesture=null;
    $("boards").classList.remove("panning");
    if(g.type==="pan")return;
    if(g.type==="stroke"){
      if(cancel)paintStrokes();
      else{
        state.page.retouch_strokes=[...g.before.strokes,g.stroke];
        ui.editor.record(g.before);
      }
      ui.editor.buttons();return;
    }
    const block=state.page.blocks[state.sel],[x,y,r,d]=block.bbox;
    drawing(false);
    if(cancel||(g.type==="new"&&(r-x<12||d-y<12))){
      ui.editor.restore(g.before);return;
    }
    if(block.bbox.some((v,i)=>v!==g.original[i]))block.manual=true;
    ui.editor.record(g.before);
    ui.editor.inspect();
  }
  for(const pane of panes){
    pane.addEventListener("wheel",e=>{
      if(!e.ctrlKey||!state.page)return;
      e.preventDefault();
      const pixels=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?pane.clientHeight:1);
      zoomTo(camera.zoom*Math.exp(-pixels*.002),pane,e);
    },{passive:false});
    pane.onpointerdown=e=>start(e,pane);
    pane.onpointermove=move;
    pane.onpointerup=e=>finish(e);
    pane.onpointercancel=pane.onlostpointercapture=e=>finish(e,true);
  }
  env.addEventListener("blur",()=>{setSpace(false);finish(null,true)});
  function cancel(){finish(null,true);drawing(false)}
  return {camera,layout,boxes,fit,view,drawing,toggleDraw,setSpace,toggleBrush,paintStrokes,cancel,pick,
          get picking(){return !!picker},
          get active(){return !!gesture},reset(){gesture=null;setSpace(false);drawing(false);fit()}};
}
