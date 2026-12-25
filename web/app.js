import {createApi} from "./api.js";
import {createCanvas} from "./canvas.js";
import {createEditor} from "./editor.js";
import {createModals} from "./modals.js";

export function createStudio(env){
  const {document,Option,Image,localStorage}=env;
  const state={pid:"",pages:[],nameNow:"",page:null,sel:0,dirty:false,filtered:false,
               busy:false,activeJob:"",memoryState:null};
  const client=createApi(env),{api}=client;
  let timer,serial=0;
  const $=id=>document.getElementById(id);
  const paths={
    folder:"M3 6h7l2 2h9v12H3z M3 10h18",
    spark:"M10 4q0 9 8 9-8 0-8 9 0-9-8-9 8 0 8-9z M19 2v6m-3-3h6",
    export:"M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
    settings:"M4 7h8m4 0h4M4 17h3m4 0h9M12 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0M7 17a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
    history:"M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v6l4 2",
    plus:"M5 12h14M12 5v14",minus:"M5 12h14",split:"M3 4h18v16H3zM12 4v16",
    box:"M5 3h3m4 0h3m4 0h2v3m0 5v3m0 4v3h-3m-5 0h-3m-5 0H3v-3m0-5v-3m0-4V3M8 12h8m-4-4v8",
    fit:"M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6",prev:"m15 5-7 7 7 7",next:"m9 5 7 7-7 7",
    scan:"M4 8V4h4m8 0h4v4m0 8v4h-4m-8 0H4v-4M8 9h8M8 12h8M8 15h5",
    check:"m4 13 5 5L20 6",trash:"M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
    filter:"M3 5h18l-7 8v6l-4 2v-8z",close:"m5 5 14 14M5 19 19 5"
  };
  document.querySelectorAll("[data-i]").forEach(b=>b.insertAdjacentHTML("afterbegin",'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[b.dataset.i]+'"/></svg>'));
  const candidateKey=()=> "refine:"+state.pid;
  const statusOK=s=>["已完成","无文字"].includes(s);
  const params=extra=>new URLSearchParams({id:state.pid,name:state.nameNow,...extra});
  const imageUrl=extra=>"/api/image?"+params(extra);
  function toast(msg){
    env.clearTimeout(timer);$("toast").textContent=msg;$("toast").hidden=false;
    timer=env.setTimeout(()=>$("toast").hidden=true,5000);
  }
  env.addEventListener("unhandledrejection",e=>toast(e.reason.message));
  env.onbeforeunload=e=>{if(state.dirty){e.preventDefault();e.returnValue=true}};
  function element(tag,text,cls){
    const e=document.createElement(tag);e.textContent=text;if(cls)e.className=cls;return e;
  }
  function allow(){return !state.dirty||env.confirm("放弃当前页尚未保存的修改？")}
  function downloadBlob(blob,filename){
    const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=filename;
    a.click();env.setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  }

  const ui={$,env,state,client,api,element,params,candidateKey,statusOK,allow,toast,controls,
            list,refresh,openPage,save,poll,downloadBlob};
  ui.canvas=createCanvas(ui);
  ui.editor=createEditor(ui);
  ui.modals=createModals(ui);

  async function list(id){
    const projects=await api("projects");
    $("projects").replaceChildren(...projects.map(p=>new Option(p.title,p.id)));
    if(!projects.length){
      state.pid="";state.pages=[];state.memoryState=null;thumbs();$("memorySummary").textContent="";
      return openPage("");
    }
    state.pid=projects.some(p=>p.id===id)?id:projects[0].id;
    localStorage.setItem("book",state.pid);$("projects").value=state.pid;
    state.filtered=false;$("filter").classList.remove("active");
    await refresh("");
  }
  $("projects").onchange=()=>allow()?list($("projects").value):$("projects").value=state.pid;
  async function refresh(name=state.nameNow){
    const current=state.pid;
    const [items,memo]=await Promise.all([api("pages?"+params()),api("memory?"+params())]);
    if(state.pid!==current)return;
    state.pages=items;state.memoryState=memo;
    const {style,pages:depth,entries}=memo.memory;
    $("memorySummary").textContent=style+" · "+depth+" 页 · "+Object.keys(entries).length+" 词";
    thumbs();
    await openPage(state.pages.find(p=>p.name===name)?.name||state.pages[0]?.name||"");
  }
  function thumbs(){
    $("total").textContent=state.pages.length;$("thumbs").replaceChildren();
    state.pages.forEach((p,i)=>{
      if(state.filtered&&statusOK(p.status))return;
      const b=element("button","",p.name===state.nameNow?"current":"");b.title=p.name+" · "+p.status;
      const img=new Image();img.loading="lazy";img.src=imageUrl({name:p.name,thumb:1});img.alt=p.name;
      const s=element("span",p.name);s.prepend(element("i","","dot "+(statusOK(p.status)?"done":p.status==="待复核"?"warn":"")));
      b.append(img,s);b.onclick=()=>{if(!state.busy&&allow())openPage(p.name)};b.dataset.index=i;$("thumbs").append(b);
    });
    if(!$("thumbs").children.length&&state.filtered)$("thumbs").append(element("p","没有待处理页","note"));
  }
  $("filter").onclick=()=>{state.filtered=!state.filtered;$("filter").classList.toggle("active",state.filtered);thumbs()};
  function controls(){
    $("pruneProject").disabled=state.busy||!state.pages.some(p=>p.revision>1);
    for(const id of ["ocr","translate","refine","history","save","draw","repair","restore","brushSize","batch","export","remove"])$(id).disabled=!state.page||state.busy;
    $("candidates").disabled=!state.page||state.busy||!localStorage.getItem(candidateKey());
    for(const id of ["projects","append","import","memory"])$(id).disabled=state.busy;
    for(const id of ["projectSettings","append","memory"])$(id).disabled=state.busy||!state.pid;
    const current=state.pages.findIndex(p=>p.name===state.nameNow);
    $("pageUp").disabled=state.busy||current<=0;
    $("pageDown").disabled=state.busy||current<0||current===state.pages.length-1;
    $("pageDelete").disabled=state.busy||current<0;
    for(const el of document.querySelectorAll(".editor input,.editor textarea,.editor select"))el.disabled=state.busy||!state.page;
    if(state.page?.blocks[state.sel]?.keep)$("zh").disabled=true;
    $("earlier").disabled=state.busy||!state.page||state.sel===0;
    $("later").disabled=state.busy||!state.page||state.sel>=state.page.blocks.length-1;
    ui.editor.buttons();
    $("paper").style.pointerEvents=state.busy?"none":"auto";
  }
  async function openPage(n){
    const seq=++serial;
    const data=n?await api("page?"+params({name:n})):null;
    if(seq!==serial)return;
    state.nameNow=n;state.page=data;state.sel=0;
    $("boards").hidden=!state.page;$("blank").hidden=!!state.page;
    const i=state.pages.findIndex(p=>p.name===n);
    for(const b of $("thumbs").querySelectorAll("button")){
      const active=Number(b.dataset.index)===i;b.classList.toggle("current",active);
      if(active)b.scrollIntoView({block:"nearest"});
    }
    $("pageNumber").textContent=(i+1)+" / "+state.pages.length;
    $("prev").disabled=i<=0;$("next").disabled=i>=state.pages.length-1;
    $("size").textContent=state.page?state.page.width+" × "+state.page.height+" px":"";
    if(state.page)$("source").src=imageUrl({});
    ui.canvas.reset();show();
  }

  function show(reset=true){
    const {page}=state;
    if(page)$("result").src=imageUrl({out:1,v:page.revision});
    $("warnings").hidden=!page?.warnings?.length;
    $("warnings").textContent=page?.warnings?.join(" · ")||"";
    ui.editor.saved(reset);
    ui.editor.inspect();
    ui.canvas.layout();
  }
  function move(step){
    if(state.busy)return;
    let p=state.pages[state.pages.findIndex(a=>a.name===state.nameNow)+step];
    if(p&&allow())openPage(p.name);
  }
  $("next").onclick=()=>move(1);$("prev").onclick=()=>move(-1);
  async function save(version){
    if(!state.page||state.busy||ui.canvas.active)return;
    if(!version&&!ui.editor.validStyle())return;
    if(!version&&!state.page.blocks.length&&!env.confirm("确认本页没有需要翻译的文字？保存后将按无文字页导出。"))return;
    state.busy=true;controls();$("saveState").textContent="渲染中…";
    try{
      const payload={id:state.pid,name:state.nameNow,revision:state.page.revision,
                     blocks:state.page.blocks,backend:$("backend").value};
      if(version)payload.version=version;
      else payload.retouch_strokes=state.page.retouch_strokes||[];
      state.page=await api(version?"restore":"save",payload);
      state.sel=Math.max(0,Math.min(state.sel,state.page.blocks.length-1));
      Object.assign(state.pages.find(p=>p.name===state.nameNow),{status:state.page.status,revision:state.page.revision});
      const index=state.pages.findIndex(p=>p.name===state.nameNow);
      const button=$("thumbs").querySelector('button[data-index="'+index+'"]');
      if(button){
        button.title=state.nameNow+" · "+state.page.status;
        button.querySelector("i").className="dot "+(statusOK(state.page.status)?"done":"warn");
        if(state.filtered&&statusOK(state.page.status)){
          button.remove();
          if(!$("thumbs").children.length)$("thumbs").append(element("p","没有待处理页","note"));
        }
      }else if(state.filtered&&!statusOK(state.page.status))thumbs();
      show(!!version);toast(state.page.warnings?.join(" · ")||"已保存并渲染");
      return true;
    }catch(e){$("saveState").textContent="保存失败";throw e}
    finally{state.busy=false;controls()}
  }
  $("save").onclick=()=>save();

  async function saveAndAdvance(){
    if(!await save())return;
    const {pages,nameNow}=state;
    const current=pages.findIndex(p=>p.name===nameNow);
    for(let i=1;i<pages.length;i++){
      const next=pages[(current+i)%pages.length];
      if(!statusOK(next.status))return openPage(next.name);
    }
    toast("没有其他待处理页，已停留在当前页");
  }

  function poll(){
    return client.poll(state.activeJob,async j=>{
      $("job").hidden=!j.busy;
      if(j.busy){
        state.activeJob=j.job_id||"";state.busy=true;controls();
        $("job").firstElementChild.textContent=(j.cancel?"正在停止":j.action==="refine"?"生成候选":j.action==="rerender"?"重绘中":"正在处理")+" · "+j.number+" / "+j.total+"   "+j.current;

      }else if(state.busy){
        state.activeJob="";state.busy=false;
        if(j.action==="refine"&&j.done)localStorage.setItem("refine:"+j.id,j.job_id);
        await refresh();
        if(j.errors?.length){ui.modals.modal("有页面未处理成功","关闭");ui.modals.note(j.errors.slice(0,12).join("\n"))}
        else toast((j.cancel?"已停止":"处理完成")+(j.learned?" · 翻译记忆新增 "+j.learned+" 条":""));
        if(j.action==="refine"&&j.id===state.pid&&j.done&&!j.errors?.length)await ui.modals.getCandidates(j.job_id);
      }
    });
  }

  const {canvas,editor}=ui;
  document.onkeydown=e=>{
    if($("modal").open||e.isComposing||e.keyCode===229||e.defaultPrevented)return;
    const key=e.key.toLowerCase();
    if(e.ctrlKey&&!e.altKey&&(key==="s"||key==="enter")){
      e.preventDefault();
      if(!e.repeat)return key==="enter"?saveAndAdvance():save();
      return;
    }
    const target=e.target;
    if(key==="escape"&&canvas.picking){canvas.cancel();return}
    if(target?.isContentEditable||target?.matches?.("input,textarea,select")||state.busy||!state.page)return;
    if(key==="escape"){canvas.cancel();return}
    if(canvas.active||e.altKey||e.metaKey)return;
    if(e.ctrlKey){
      if(key==="z"||key==="y"){
        e.preventDefault();
        if(key==="y"||e.shiftKey)editor.redo();else editor.undo();
      }
      return;
    }
    if(key===" "){e.preventDefault();canvas.setSpace(true);return}
    if(key==="tab"&&state.page.blocks.length){
      e.preventDefault();editor.select(state.sel+(e.shiftKey?-1:1));return;
    }
    if(key==="delete"||key==="b"){
      e.preventDefault();
      if(!e.repeat){if(key==="delete")editor.remove();else canvas.toggleDraw()}
    }
    if(key==="r"||key==="e"){
      e.preventDefault();
      if(!e.repeat)canvas.toggleBrush(key==="r"?"repair":"restore");
    }
    if(key==="arrowright")move(1);
    if(key==="arrowleft")move(-1);
  };
  document.onkeyup=e=>{if(e.key===" ")canvas.setSpace(false)};
  ui.start=async()=>{
    try{await editor.loadFonts()}catch{toast("字体库加载失败，仍可使用自动字体")}
    await list(localStorage.getItem("book"));
    return poll();
  };
  return ui;
}

if(typeof window!=="undefined")createStudio(window).start();
