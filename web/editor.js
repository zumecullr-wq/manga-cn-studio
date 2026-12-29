const LIMIT=50;

export function createEditor(ui){
  const {$,state,element,env}=ui;
  const {Option}=env;
  const past=[],future=[];
  let baseline="",backend="median";

  const editable=()=>state.page&&!state.busy&&!ui.canvas.active;
  // Completed strokes are immutable. Snapshots can share the point arrays.
  const strokes=()=>state.page?.retouch_strokes||[];
  const snapshot=()=>({blocks:structuredClone(state.page.blocks),sel:state.sel,backend,strokes:strokes()});
  const content=()=>JSON.stringify([state.page?.blocks,backend,strokes()]);
  function buttons(){
    $("undo").disabled=!editable()||!past.length;
    $("redo").disabled=!editable()||!future.length;
    $("remove").disabled=!editable()||!state.page.blocks.length;
    $("clearBrush").disabled=!editable()||!strokes().length;
  }
  function sync(){
    const {page}=state;
    state.dirty=!!page&&content()!==baseline;
    $("saveState").textContent=state.dirty?"有未保存的修改":page?.revision?"已保存 · V"+page.revision:"";
    $("saveState").style.color=state.dirty?"#ffcd60":"";
    $("previewStatus").textContent=state.dirty?"待渲染":page?.status||"";
    buttons();
  }
  function saved(reset=true){
    if(reset)past.length=0;
    future.length=0;
    backend=state.page?.backend||"median";
    $("backend").value=backend;
    baseline=content();sync();ui.canvas.paintStrokes();
  }
  function record(before){
    if(JSON.stringify([before.blocks,before.backend,before.strokes])===content())return;
    past.push(before);
    if(past.length>LIMIT)past.shift();
    future.length=0;
    sync();
  }
  function restore(frame){
    state.page.blocks=frame.blocks;
    state.page.retouch_strokes=frame.strokes;
    ui.canvas.paintStrokes();
    state.sel=frame.sel;
    $("backend").value=backend=frame.backend;
    sync();inspect();
  }
  function step(from,to){
    if(!editable()||!from.length)return;
    ui.canvas.drawing(false);
    to.push(snapshot());restore(from.pop());
  }
  const undo=()=>step(past,future),redo=()=>step(future,past);
  $("undo").onclick=undo;$("redo").onclick=redo;
  function select(index){
    if(!editable()||!state.page.blocks.length)return;
    if(ui.canvas.picking)ui.canvas.drawing(false);
    const n=state.page.blocks.length;
    state.sel=(index+n)%n;
    inspect();
    $("tabs").children[state.sel]?.scrollIntoView({block:"nearest"});
  }
  const ids=["ja","zh","fixed_size","keep","direction","fill","bold"];
  const swatches={text_color:"#000000",stroke_color:"#ffffff",plate_color:"#ffffff"};
  const numbers={angle:0,stroke_width:"",stroke_ratio:.14};
  let fonts=[];
  async function loadFonts(){
    fonts=(await ui.api("fonts")).fonts;
    showFont(state.page?.blocks[state.sel]?.font||"");
  }
  function showFont(value){
    const list=$("font");
    list.replaceChildren(new Option("自动",""),...fonts.map(f=>new Option(f.label,f.id)));
    if(value&&!fonts.some(f=>f.id===value))list.add(new Option(value+"（缺失）",value));
    list.value=value;
  }
  function showStyle(b){
    showFont(b.font||"");
    $("cover_mode").checked=!!b.cover_mode;
    for(const id in numbers)$(id).value=b[id]??numbers[id];
    for(const id in swatches){
      $(id).value=b[id]||swatches[id];
      $(id+"_value").textContent=b[id]||"自动";
    }
  }
  function validStyle(){
    return !state.page?.blocks[state.sel]||Object.keys(numbers).every(id=>$(id).reportValidity?.()!==false);
  }
  function setStyle(id,value){
    if(!editable()||!state.page.blocks[state.sel])return;
    edit(b=>{
      if(value===""||value===false||value===numbers[id])delete b[id];
      else b[id]=value;
    });
  }
  $("font").onchange=()=>setStyle("font",$("font").value);
  $("cover_mode").onchange=()=>setStyle("cover_mode",$("cover_mode").checked);
  $("resetAngle").onclick=()=>setStyle("angle",0);
  for(const id in swatches){
    $(id).onchange=()=>setStyle(id,$(id).value);
    $(id+"_clear").onclick=()=>setStyle(id,"");
    $(id+"_pick").onclick=()=>ui.canvas.pick(id);
  }
  for(const id in numbers){
    $(id).oninput=()=>{
      if(!editable()||$(id).validity?.valid===false)return;
      const before=snapshot(),b=state.page.blocks[state.sel],raw=$(id).value;
      if(raw===""||Number(raw)===numbers[id])delete b[id];
      else b[id]=Number(raw);
      record(before);
      if(id==="angle")ui.canvas.boxes();
    };
    $(id).onchange=()=>{if($(id).reportValidity?.()===false)showStyle(state.page.blocks[state.sel])};
  }
  function showSizeHint(b){
    const badge=$("sizeNow"),input=$("fixed_size");
    if(!badge||!input)return;
    const fixed=Number(b.fixed_size)||0;
    const actual=Number(b.rendered_size)||0;
    const est=Number(b.size)||0;
    if(fixed>0){
      badge.textContent="固定 "+fixed+" px";
      input.placeholder="自动";
    }else if(actual>0){
      badge.textContent="当前 "+Math.round(actual)+" px";
      input.placeholder="自动 · "+Math.round(actual)+" px";
    }else if(est>0){
      badge.textContent="约 "+Math.round(est)+" px";
      input.placeholder="自动 · 约 "+Math.round(est)+" px";
    }else{
      badge.textContent="自动";
      input.placeholder="自动";
    }
  }
  function inspect(){
    ui.canvas.boxes();$("tabs").replaceChildren();
    state.page?.blocks.forEach((b,i)=>{
      let t=element("button",String(i+1).padStart(2,"0"),state.sel===i?"active":"");
      if((b.review?.length&&!b.checked)||(b.translation_review?.length&&!b.translation_checked)){
        t.textContent+=" !";t.classList.add("flagged");
      }
      t.title=[b.ja,...(b.review||[]),...(b.translation_review||[])].join(" · ");t.onclick=()=>{select(i)};$("tabs").append(t);
    });
    let b=state.page?.blocks[state.sel];
    $("edit").hidden=!b;$("nodata").hidden=!!b;
    if(b){
      showStyle(b);
      showSizeHint(b);
      $("orderLabel").textContent="阅读顺序 "+(state.sel+1)+" / "+state.page.blocks.length;
      ids.forEach(id=>{
        if(id==="keep")$(id).checked=!!b.keep;
        else if(id==="bold")$(id).value=b.weight==="regular"?"regular":(b.bold||b.weight==="bold")?"1":"0";
        else $(id).value=b[id]||"";
      });
      $("count").textContent=b.zh.length+" 字";
      $("confidence").textContent=b.manual?"手动框选":"识别置信度 "+Math.round(b.prob*100)+"%";
      $("reviewPanel").hidden=!b.review?.length;
      $("reviewReason").textContent=(b.review||[]).join(" · ");
      $("checked").checked=!!b.checked;
      const people=Object.entries(state.memoryState?.memory.entries||{}).filter(([,v])=>v.kind==="character");
      $("speakerLabel").hidden=!people.length&&!b.speaker;
      $("speaker").replaceChildren(new Option("未指定，由上下文判断",""),
        ...people.map(([k,v])=>new Option((v.auto?"待确认 · ":"")+v.zh+" · "+k,k)));
      if(b.speaker&&!people.some(([k])=>k===b.speaker))$("speaker").add(new Option(b.speaker+"（旧记录）",b.speaker));
      $("speaker").value=b.speaker||"";
      $("qaPanel").hidden=!b.translation_review?.length||!!b.keep;
      $("qaReason").textContent=(b.translation_review||[]).join(" · ");
      $("qaLabel").hidden=!b.zh;
      $("qaChecked").checked=!!b.translation_checked;
      $("locked").checked=!!b.locked;
    }
    ui.controls();
  }

  function edit(change){
    if(!editable())return;
    const before=snapshot();
    change(state.page.blocks[state.sel]);
    record(before);inspect();
  }
  $("speaker").onchange=()=>edit(b=>{b.speaker=$("speaker").value});
  $("qaChecked").onchange=()=>edit(b=>{b.translation_checked=$("qaChecked").checked});
  $("checked").onchange=()=>edit(b=>{b.checked=$("checked").checked});
  $("locked").onchange=()=>edit(b=>{
    b.locked=$("locked").checked;b.unlock=!b.locked;
  });
  $("backend").onchange=()=>edit(()=>{backend=$("backend").value});
  function remove(){
    if(!state.page?.blocks.length)return;
    if(ui.canvas.picking)ui.canvas.drawing(false);
    edit(()=>{
      state.page.blocks.splice(state.sel,1);
      state.sel=Math.max(0,state.sel-1);
    });
  }
  $("remove").onclick=remove;
  $("clearBrush").onclick=()=>{
    if(!editable()||!strokes().length)return;
    edit(()=>{state.page.retouch_strokes=[]});
    ui.canvas.paintStrokes();
  };
  function reorder(offset){
    const next=state.sel+offset;
    if(!editable()||next<0||next>=state.page.blocks.length)return;
    edit(()=>{
      const {blocks}=state.page;
      blocks.splice(next,0,blocks.splice(state.sel,1)[0]);
      state.sel=next;
    });
    $("tabs").children[next]?.scrollIntoView({block:"nearest"});
  }
  $("earlier").onclick=()=>reorder(-1);
  $("later").onclick=()=>reorder(1);
  for(const id of ids)$(id).oninput=()=>{
    if(!editable())return;
    const before=snapshot(),b=state.page.blocks[state.sel];
    if(id==="bold"){
      const v=$(id).value;
      b.bold=(v==="1"||v==="bold");
      if(v==="regular")b.weight="regular";
      else delete b.weight;
    }else{
      b[id]=id==="keep"?$(id).checked:id==="fixed_size"?Number($(id).value): $(id).value;
    }
    if(id==="fixed_size")showSizeHint(b);
    if(["ja","zh","keep"].includes(id)){
      if(id==="zh"){
        b.locked=!!b.zh.trim();delete b.unlock;
        $("locked").checked=b.locked;
      }
      b.translation_review=[];
      b.translation_checked=false;$("qaChecked").checked=false;
      $("qaPanel").hidden=true;
      if(id==="ja"){b.checked=false;$("checked").checked=false}
    }
    $("count").textContent=b.zh.length+" 字";$("zh").disabled=!!b.keep;record(before);
  };

  return {inspect,snapshot,restore,record,saved,buttons,select,undo,redo,remove,loadFonts,setStyle,validStyle};
}
