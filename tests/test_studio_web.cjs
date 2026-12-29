// Run with node --test tests/test_studio_web.cjs. No browser or live server needed.
const assert = require("node:assert/strict");
const {test} = require("node:test");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
let createStudio;
require("node:test").before(async()=>{
  ({createStudio}=await import("../web/app.js"));
});
const read = name => readFileSync(join(__dirname,"..","web",name),"utf8");
const html = read("index.html");

function studio(){
  function element(tag="div"){
    const classes=new Set();
    return {
      tagName:tag.toUpperCase(),children:[],style:{},dataset:{},listeners:{},value:"",
      classList:{add:(...names)=>names.forEach(n=>classes.add(n)),
        remove:(...names)=>names.forEach(n=>classes.delete(n)),contains:n=>classes.has(n),
        toggle(n,on){if(on??!classes.has(n))classes.add(n);else classes.delete(n)}},
      addEventListener(type,fn){this.listeners[type]=fn},
      setPointerCapture(id){this.pointer=id},scrollIntoView(){},setAttribute(k,v){this[k]=v},
      add(option){this.children.push(option);if(option.selected||this.children.length===1)this.value=option.value},
      replaceChildren(...items){this.children=[];this.append(...items)},
      append(...items){for(const item of items){item.parentNode=this;this.children.push(item)}},
      prepend(item){this.children.unshift(item)},
      querySelectorAll(tag){return this.children.filter(e=>e.tagName===tag.toUpperCase())},
      querySelector(){return null},
      closest(selector){
        if(selector==="#paper"&&this.id==="paper"||selector===".box"&&this.className?.split(" ").includes("box"))return this;
        return this.parentNode?.closest(selector);
      },
      getBoundingClientRect(){
        const [x,y]=(this.style.transform?.match(/-?[\d.]+(?=px)/g)||[0,0]).map(Number);
        return {width:parseFloat(this.style.width)||this.clientWidth,height:parseFloat(this.style.height)||this.clientHeight,
                left:(this.left||0)+x,top:(this.top||0)+y};
      },
      showModal(){this.open=true},close(){this.open=false}
    };
  }
  const nodes=Object.fromEntries([...html.matchAll(/<(\w+)[^>]*\sid="([^"]+)"/g)].map(([,tag,id])=>[id,{...element(tag),id}]));
  nodes.paper.append(nodes.boxes);
  nodes.modes.append(...["both","src","result"].map(mode=>({...element("button"),dataset:{mode}})));
  for(const pane of [nodes.sourcePane,nodes.resultPane])Object.assign(pane,{clientWidth:400,clientHeight:500});
  nodes.resultPane.left=420;
  const context={
    document:{getElementById:id=>nodes[id],createElement:element,querySelectorAll:()=>[]},
    addEventListener(){},localStorage:{getItem(){},setItem(){}},Image:class{},
    Option:class {constructor(text,value,_,selected){Object.assign(this,{text,value,selected})}},
    ResizeObserver:class {observe(){}},setTimeout(){},clearTimeout(){},
    fetch:async()=>{throw Error("意外请求")}
  };
  const app=createStudio(context);
  return {nodes,context,app,submit:()=>nodes.form.onsubmit({preventDefault(){}})};
}

function workbench(){
  const fixture=studio(),{nodes,app,context}=fixture;
  const pages=["a.png","b.png","c.png"].map((name,i)=>({name,status:i===1?"已完成":"待复核",revision:1}));
  const blocks=["昨天","今天"].map((zh,i)=>({zh,ja:i?"今日":"昨日",bbox:[50,60+i*100,150,120+i*100],
    direction:"auto",fixed_size:0,fill:"auto",bold:false,keep:false,locked:false,manual:false}));
  const makePage=()=>({blocks:structuredClone(blocks),width:400,height:500,revision:1,warnings:[],status:"待复核",backend:"median"});
  Object.assign(app.state,{pid:"book",nameNow:pages[0].name,pages,page:makePage(),memoryState:{memory:{entries:{}}}});
  app.editor.saved();app.editor.inspect();app.canvas.fit();
  function key(key,extra={}){
    const event={key,target:{matches:()=>false},preventDefault(){this.defaultPrevented=true},...extra};
    event.result=context.document.onkeydown(event);
    return event;
  }
  function drag(target,from,to,options={}){
    const {pane=nodes.sourcePane,button=0,cancel=false}=options;
    const event={pointerId:7,button,target,clientX:from[0],clientY:from[1],preventDefault(){}};
    pane.onpointerdown(event);
    pane.onpointermove({...event,clientX:to[0],clientY:to[1]});
    (cancel?pane.onpointercancel:pane.onpointerup)(event);
  }
  return {...fixture,key,drag,makePage,state:app.state};
}

test("真实 ES 模块入口完成初始化，静态工具和任务轮询均已绑定",async()=>{
  const {nodes,context,app,makePage}=workbench();
  assert.match(html,/<script type="module" src="\/app\.js"><\/script>/);
  for(const name of ["api","editor","canvas","modals"]){
    assert.match(read("app.js"),new RegExp('from "\\./'+name+'\\.js"'));
    assert.doesNotMatch(read(name+".js"),/from ["']\.\/app\.js/);
  }
  for(const id of ["undo","redo","draw","next","prev","batch","translate","refine","ocr","export","import",
                   "pageUp","pageDown","pageDelete","projectSettings","history","memory","remove","save","cancel",
                   "earlier","later","fit","plus","minus","zoom","system","candidates"]){
    assert.equal(typeof nodes[id].onclick,"function",id);
  }
  const routes=[];
  context.fetch=async(url,opts)=>{
    assert.equal(opts.headers["X-Studio"],"local");
    const route=url.split("?")[0].slice(5);
    routes.push(route);
    const data={fonts:{fonts:[]},projects:[{id:"one",title:"测试"}],pages:[{name:"x.png",status:"待复核",revision:1}],
                memory:{memory:{entries:{},style:"自然口语",pages:1}},page:makePage(),job:{busy:false}};
    return {ok:true,json:async()=>data[route]};
  };
  await app.start();
  assert.deepEqual(routes,["fonts","projects","pages","memory","page","job"]);
  assert.equal(app.state.nameNow,"x.png");
  assert.equal(nodes.undo.disabled,true);
});

test("统一请求提取 409、413、423、503 和非 JSON 错误，保留二进制上传",async()=>{
  const {app,context}=studio();
  for(const status of [409,413,423,503]){
    context.fetch=async()=>({ok:false,status,json:async()=>({error:"原因"+status,code:"code"})});
    await assert.rejects(app.api("save",{}),{message:"原因"+status,status,code:"code"});
    context.fetch=async()=>({ok:false,status,json:async()=>{throw SyntaxError()}});
    await assert.rejects(app.api("save",{}),err=>err.status===status&&err.message.length>4);
  }
  const payload=Buffer.from("contents");
  context.fetch=async(url,options)=>{
    assert.equal(options.headers["X-Studio"],"local");
    assert.equal(options.headers["Content-Type"],"application/octet-stream");
    assert.equal(options.body,payload);
    return {ok:true,json:async()=>({})};
  };
  await app.api("upload",payload,true);
});

test("双栏独立裁切，右栏 Ctrl+滚轮锚点固定、高亮对齐，单栏切换保持视图",()=>{
  const {nodes,app,key}=workbench();
  assert.match(read("style.css"),/\.pane\{[^}]*overflow:hidden/);
  assert.match(read("style.css"),/#highlight\{[^}]*pointer-events:none/);
  let prevented=false;
  const wheel=nodes.resultPane.listeners.wheel;
  wheel({ctrlKey:true,clientX:720,clientY:150,deltaY:-300,preventDefault(){prevented=true}});
  assert.equal(prevented,true);
  const r=nodes.paper.getBoundingClientRect();
  assert.ok(r.width>400);
  assert.deepEqual(r,nodes.translation.getBoundingClientRect());
  assert.ok(Math.abs((300-r.left)/r.width-.75)<1e-9);
  assert.ok(Math.abs((150-r.top)/r.height-.30)<1e-9);
  assert.equal(nodes.resultPane.clientWidth,400);
  assert.equal(nodes.highlight.hidden,false);
  assert.deepEqual(nodes.highlight.style,nodes.boxes.children[0].style);
  assert.equal(nodes.highlight.style.top,"12%");
  key("Tab");
  assert.equal(nodes.highlight.style.top,"32%");
  nodes.modes.children[2].onclick();
  assert.ok(nodes.left.hidden&&!nodes.right.hidden);
  assert.equal(nodes.translation.style.width,r.width+"px");
  nodes.modes.children[1].onclick();
  assert.ok(!nodes.left.hidden&&nodes.right.hidden);
  nodes.modes.children[0].onclick();
  for(let i=0;i<20;i++)nodes.plus.onclick();
  assert.equal(app.canvas.camera.zoom,4);
  for(let i=0;i<20;i++)nodes.minus.onclick();
  assert.equal(app.canvas.camera.zoom,.25);
  nodes.zoom.onclick();
  assert.deepEqual(app.canvas.camera,{zoom:1,cx:.5,cy:.5});
});

test("空格左拖和中键拖动两栏同步平移，不误触画框或修改选中框",()=>{
  const {app,state,context,nodes,key,drag}=workbench();
  const original=structuredClone(state.page.blocks);
  key("b");nodes.plus.onclick();
  assert.equal(key(" ").defaultPrevented,true);
  assert.ok(nodes.boards.classList.contains("grab"));
  drag(nodes.boxes.children[1],[50,80],[100,80]);
  assert.equal(app.canvas.camera.cx,.4);
  assert.deepEqual(nodes.paper.getBoundingClientRect(),nodes.translation.getBoundingClientRect());
  context.document.onkeyup({key:" "});
  assert.ok(!nodes.boards.classList.contains("grab"));
  drag(nodes.result,[600,20],[600,145],{pane:nodes.resultPane,button:1});
  assert.equal(app.canvas.camera.cy,.3);
  assert.deepEqual(nodes.paper.getBoundingClientRect(),nodes.translation.getBoundingClientRect());
  assert.deepEqual(state.page.blocks,original);
  assert.equal(state.sel,0);
  assert.equal(state.dirty,false);
  assert.ok(nodes.undo.disabled);
  nodes.fit.onclick();
  assert.equal(app.canvas.camera.zoom,1);
});

test("新增、拖动、缩放、排序和删除每次只记一步，可撤销、重做及取消",()=>{
  const {nodes,state,key,drag}=workbench();
  key("B");assert.ok(nodes.draw.classList.contains("active"));
  drag(nodes.paper,[270,320],[220,260]);
  assert.equal(state.sel,2);
  assert.deepEqual(state.page.blocks[2].bbox,[220,260,270,320]);
  drag(nodes.boxes.children[2],[240,290],[250,300]);
  assert.deepEqual(state.page.blocks[2].bbox,[230,270,280,330]);
  drag(nodes.boxes.children[2].children[1],[280,330],[305,370]);
  assert.deepEqual(state.page.blocks[2].bbox,[230,270,305,370]);
  nodes.earlier.onclick();
  assert.equal(state.sel,1);
  key("Delete");assert.equal(state.page.blocks.length,2);
  key("z",{ctrlKey:true});
  assert.deepEqual(state.page.blocks[1].bbox,[230,270,305,370]);
  nodes.undo.onclick();assert.equal(state.sel,2);
  nodes.undo.onclick();assert.deepEqual(state.page.blocks[2].bbox,[230,270,280,330]);
  nodes.undo.onclick();assert.deepEqual(state.page.blocks[2].bbox,[220,260,270,320]);
  nodes.undo.onclick();
  assert.equal(state.page.blocks.length,2);
  assert.ok(!state.dirty&&nodes.undo.disabled&&!nodes.redo.disabled);
  key("Y",{ctrlKey:true});key("Z",{ctrlKey:true,shiftKey:true});
  assert.deepEqual(state.page.blocks[2].bbox,[230,270,280,330]);
  nodes.redo.onclick();assert.deepEqual(state.page.blocks[2].bbox,[230,270,305,370]);
  drag(nodes.boxes.children[2],[240,290],[0,0],{cancel:true});
  assert.deepEqual(state.page.blocks[2].bbox,[230,270,305,370]);
  nodes.remove.onclick();
  assert.ok(nodes.redo.disabled);
});

test("字段、保护与排版快照支持 50 步，原生输入撤销、输入法和弹窗优先",()=>{
  const {state,nodes,key,app}=workbench();
  for(const [id,value] of Object.entries({ja:"今",zh:"现在",direction:"vertical",fixed_size:"26",bold:"1",fill:"white",keep:true})){
    if(id==="keep")nodes[id].checked=value;
    else nodes[id].value=value;
    nodes[id].oninput();
  }
  nodes.locked.checked=false;nodes.locked.onchange();
  nodes.backend.value="lama";nodes.backend.onchange();
  const edited=structuredClone(state.page.blocks);
  for(const tag of ["input","textarea","select","editable"]){
    const target={matches:q=>q.split(",").includes(tag),isContentEditable:tag==="editable"};
    for(const [k,opts] of [["z",{ctrlKey:true}],["Z",{ctrlKey:true,shiftKey:true}],["y",{ctrlKey:true}],
                           ["b",{}],["Tab",{}],["Delete",{}]]){
      assert.ok(!key(k,{target,...opts}).defaultPrevented);
    }
  }
  key("Delete",{isComposing:true});
  nodes.modal.open=true;key("Delete");key("Tab");key("z",{ctrlKey:true});nodes.modal.open=false;
  assert.deepEqual(state.page.blocks,edited);
  assert.equal(state.sel,0);
  for(let i=0;i<9;i++)app.editor.undo();
  assert.ok(!state.dirty&&nodes.undo.disabled);
  assert.equal(nodes.backend.value,"median");
  for(let i=0;i<9;i++)app.editor.redo();
  assert.deepEqual(state.page.blocks,edited);
  assert.equal(nodes.backend.value,"lama");
  for(let i=0;i<55;i++){nodes.ja.value=String(i);nodes.ja.oninput()}
  for(let i=0;i<52;i++)app.editor.undo();
  assert.equal(state.page.blocks[0].ja,"4");
  assert.ok(nodes.undo.disabled);
});

test("Tab 双向循环，输入区允许保存，Ctrl+Enter 按页序跳过已完成页并循环，历史恢复清空栈",async()=>{
  const {state,context,nodes,key,makePage,app}=workbench();
  key("Tab",{shiftKey:true});assert.equal(state.sel,1);
  key("Tab");assert.equal(state.sel,0);
  key("Tab");key("Tab");assert.equal(state.sel,0);
  const requests=[];
  context.fetch=async(url,opts)=>{
    requests.push(url);
    return {ok:true,json:async()=>url.startsWith("/api/page?")?makePage():
      {...makePage(),revision:2,blocks:JSON.parse(opts.body).blocks,status:"已完成"}};
  };
  const input={ctrlKey:true,target:{matches:()=>true}};
  nodes.zh.value="新译";nodes.zh.oninput();
  await key("s",input).result;
  assert.equal(requests[0],"/api/save");
  assert.equal(state.dirty,false);
  assert.ok(!nodes.undo.disabled);
  await key("Enter",input).result;
  assert.equal(state.nameNow,"c.png");
  assert.ok(requests[2].includes("name=c.png"));
  assert.ok(nodes.undo.disabled&&nodes.redo.disabled&&!state.dirty);
  state.pages[0].status="待复核";
  await key("Enter",input).result;
  assert.equal(state.nameNow,"a.png");
  key("Delete");
  await app.save(1);
  assert.equal(requests.at(-1),"/api/restore");
  assert.ok(nodes.undo.disabled&&nodes.redo.disabled&&!state.dirty);
  await key("Enter",input).result;
  assert.equal(state.nameNow,"a.png");
  assert.match(nodes.toast.textContent,/没有其他待处理页/);
  context.fetch=async()=>({ok:false,status:409,json:async()=>({error:"保存冲突"})});
  key("Delete");
  context.confirm=()=>true;
  await assert.rejects(key("Enter",input).result,/保存冲突/);
  assert.equal(state.nameNow,"a.png");
  assert.ok(state.dirty&&!nodes.undo.disabled);
});

test("弹窗提交串行，过时的异步操作不能关闭或污染新弹窗",async()=>{
  const {app,nodes,submit}=studio();
  let release,calls=0;
  app.modals.modal("预览","确认",async()=>{
    calls++;
    await new Promise(resolve=>{release=resolve});
    throw Error("过时的错误");
  });
  const pending=submit();
  await submit();assert.equal(calls,1);
  app.modals.modal("新对话框","确定");
  release();await pending;
  assert.equal(nodes.modal.open,true);
  assert.equal(nodes.dialogError.textContent,"");
  assert.equal(nodes.submit.disabled,false);
});


test("放大并平移后画框仍映射到原图像素，过小的框不记入历史",()=>{
  const {nodes,state,key,drag}=workbench();
  for(let i=0;i<4;i++)nodes.plus.onclick();
  drag(nodes.result,[620,250],[700,200],{pane:nodes.resultPane,button:1});
  const rect=nodes.paper.getBoundingClientRect();
  const pixel=(x,y)=>[rect.left+x*2,rect.top+y*2];
  key("b");drag(nodes.paper,pixel(100,220),pixel(103,224));
  assert.ok(nodes.undo.disabled&&!state.dirty);
  key("b");drag(nodes.paper,pixel(100,220),pixel(190,320));
  assert.deepEqual(state.page.blocks[2].bbox,[100,220,190,320]);
  assert.deepEqual(nodes.highlight.style,{left:"25%",top:"44%",width:"22.5%",height:"20%"});
  nodes.undo.onclick();
  assert.equal(state.page.blocks.length,2);
  assert.ok(nodes.undo.disabled&&!state.dirty);
});

test("重新识别和翻译完成后重载页面并清空撤销、重做及未保存标记",async()=>{
  for(const action of ["ocr","translate"]){
    const {app,context,state,nodes,makePage,key}=workbench();
    nodes.ja.value="原文已改";nodes.ja.oninput();
    key("Delete");nodes.undo.onclick();
    assert.ok(!nodes.undo.disabled&&!nodes.redo.disabled);
    let resume;
    nodes.job.firstElementChild={};
    context.setTimeout=(fn,ms)=>{if(ms===650)resume=fn};
    const paths=[];
    const page=makePage();
    page.blocks[0].zh="新任务译文";
    context.fetch=async url=>{
      paths.push(url);
      const route=url.split("?")[0];
      const data={"/api/job":{job_id:"j1",busy:!url.includes("?"),action,current:"a.png",number:1,total:1},
        "/api/pages":state.pages,"/api/memory":state.memoryState,"/api/page":page};
      return {ok:true,json:async()=>data[route]};
    };
    await app.poll();
    assert.ok(state.busy&&nodes.undo.disabled&&nodes.redo.disabled);
    await resume();
    assert.equal(paths[1],"/api/job?job_id=j1");
    assert.equal(state.page.blocks[0].zh,"新任务译文");
    assert.ok(!state.busy&&!state.dirty&&nodes.undo.disabled&&nodes.redo.disabled);
  }
});


// A small integer canvas so the test checks actual paint coverage and overwrite order.
function brushes(){
  const fixture=workbench(),{nodes}=fixture;
  const layer=nodes.brushLayer;
  const pixels=Buffer.alloc(400*500);
  for(const prop of ["width","height"]){
    let value=0;
    Object.defineProperty(layer,prop,{get:()=>value,set:n=>{value=n;pixels.fill(0)}});
  }
  const ctx={
    clearRect(){pixels.fill(0)},
    fillRect(x,y,w,h){
      assert.equal(h,1);
      if(y<0||y>=layer.height||x>=layer.width||x+w<=0)return;
      const color={"#ff6559":1,"#27d8b1":2}[this.fillStyle];
      assert.ok(color);
      pixels.fill(color,y*400+Math.max(0,x),y*400+Math.min(x+w,layer.width));
    }
  };
  layer.getContext=type=>{assert.equal(type,"2d");return ctx};
  return {...fixture,pixels,at:(x,y)=>pixels[y*400+x]};
}

test("画框、重修、恢复互斥，Escape 退出，输入区和弹窗内不切换画笔",()=>{
  const {nodes,key,app}=brushes();
  const active=()=>["repair","restore","draw"].filter(id=>nodes[id].classList.contains("active"));
  assert.match(read("style.css"),/#brushLayer\{[^}]*pointer-events:none/);
  nodes.modes.children[2].onclick();
  key("R");assert.deepEqual(active(),["repair"]);assert.ok(!nodes.left.hidden);
  key("e");assert.deepEqual(active(),["restore"]);
  key("B");assert.deepEqual(active(),["draw"]);
  nodes.repair.onclick();assert.deepEqual(active(),["repair"]);
  nodes.restore.onclick();assert.deepEqual(active(),["restore"]);
  key("Escape");assert.deepEqual(active(),[]);
  for(const target of [{matches:()=>true},{isContentEditable:true}]){
    key("r",{target});key("e",{target});
    assert.deepEqual(active(),[]);
  }
  app.modals.modal("测试","确认");
  key("e");assert.deepEqual(active(),[]);
  nodes.close.onclick();
  key("r");key("r");assert.deepEqual(active(),[]);
});

test("画笔从 25% 到 400% 映射回原图像素，空格及中键优先平移",()=>{
  const {nodes,state,context,app,key,drag,at}=brushes();
  key("r");
  nodes.brushSize.value="12";nodes.brushSize.oninput();
  assert.equal(nodes.brushValue.textContent,"12 px");
  const wheel=deltaY=>nodes.sourcePane.listeners.wheel({ctrlKey:true,deltaY,clientX:200,clientY:250,preventDefault(){}});
  wheel(1200);
  assert.equal(app.canvas.camera.zoom,.25);
  drag(nodes.paper,[175,225],[200,250]);
  assert.deepEqual(state.page.retouch_strokes,[{mode:"repair",size:12,points:[[100,150],[200,250]]}]);
  assert.equal(at(150,200),1);
  wheel(-1600);assert.equal(app.canvas.camera.zoom,4);
  key(" ");
  drag(nodes.paper,[100,100],[140,180]);
  context.document.onkeyup({key:" "});
  drag(nodes.paper,[100,100],[140,100],{button:1});
  assert.equal(state.page.retouch_strokes.length,1);
  assert.deepEqual(nodes.paper.getBoundingClientRect(),nodes.translation.getBoundingClientRect());
  key("e");drag(nodes.paper,[280,330],[320,370]);
  assert.deepEqual(state.page.retouch_strokes[1],{mode:"restore",size:12,points:[[200,250],[210,260]]});
  assert.equal(at(200,250),2);
  assert.equal(at(100,150),1);
  assert.equal(at(0,0),0);
  assert.deepEqual([nodes.brushLayer.width,nodes.brushLayer.height],[400,500]);
  drag(nodes.paper,[320,370],[360,410],{cancel:true});
  assert.equal(state.page.retouch_strokes.length,2);
  assert.equal(at(220,270),0);
});

test("画笔覆盖层与后端光栅化一致，含奇偶直径、交叉笔画和边缘截断",()=>{
  const {state,app,pixels}=brushes();
  state.page.retouch_strokes=[
    {mode:"repair",size:17,points:[[0,0],[111,231],[400,500]]},
    {mode:"restore",size:24,points:[[0,144],[254,144]]}
  ];
  app.canvas.paintStrokes();
  const digest=require("node:crypto").createHash("sha256").update(pixels).digest("hex");
  assert.equal(digest,"06322cc13e4dbfc0cdb490b2bbcc713c465124e7785253dc324dcb11d578fb29");
});

test("单击、连续笔画与清除各占一步，撤销重做还原原有覆盖颜色和保存状态",()=>{
  const {nodes,state,key,at,drag}=brushes();
  const undo=()=>key("z",{ctrlKey:true}),redo=()=>key("y",{ctrlKey:true});
  assert.ok(nodes.clearBrush.disabled);
  key("r");drag(nodes.paper,[120,100],[120,100]);
  assert.ok(state.dirty&&!nodes.clearBrush.disabled);
  assert.deepEqual(state.page.retouch_strokes[0].points,[[120,100]]);
  key("e");drag(nodes.paper,[120,100],[150,110]);
  assert.equal(at(120,100),2);
  nodes.clearBrush.onclick();
  assert.ok(nodes.clearBrush.disabled&&nodes.brushLayer.hidden&&!state.dirty);
  undo();assert.equal(at(120,100),2);
  undo();assert.equal(at(120,100),1);
  undo();assert.ok(nodes.undo.disabled&&!state.dirty&&nodes.brushLayer.hidden);
  redo();redo();assert.equal(at(120,100),2);
  redo();assert.ok(!state.dirty&&nodes.brushLayer.hidden&&nodes.redo.disabled);
  key("R");
  for(let i=0;i<53;i++)drag(nodes.paper,[i,30],[i,30]);
  for(let i=0;i<53;i++)undo();
  assert.equal(state.page.retouch_strokes.length,3);
  assert.ok(nodes.undo.disabled);
});

test("保存提交笔画及显式清空，换页和恢复历史重置覆盖层与撤销栈",async()=>{
  const {nodes,state,context,app,key,drag,at,makePage}=brushes();
  const requests=[];
  let original;
  context.fetch=async(url,opts)=>{
    const q=opts.body?JSON.parse(opts.body):{};
    requests.push(q);
    const result=makePage();
    if(url==="/api/save"){
      original??=q.retouch_strokes;
      if(q.retouch_strokes.length)result.retouch_strokes=q.retouch_strokes;
    }else if(url==="/api/restore")result.retouch_strokes=original;
    return {ok:true,json:async()=>result};
  };
  key("R");drag(nodes.paper,[100,100],[120,134]);
  await key("s",{ctrlKey:true}).result;
  assert.deepEqual(requests[0].retouch_strokes,[{mode:"repair",size:24,points:[[100,100],[120,134]]}]);
  assert.ok(!state.dirty&&!nodes.brushLayer.hidden);
  nodes.clearBrush.onclick();assert.ok(state.dirty);
  await app.save();
  assert.deepEqual(requests[1].retouch_strokes,[]);
  assert.ok(nodes.brushLayer.hidden);
  await app.save(1);
  assert.equal(requests[2].version,1);
  assert.equal(at(100,100),1);
  assert.ok(!state.dirty&&nodes.undo.disabled&&nodes.redo.disabled);
  await app.openPage("b.png");
  assert.ok(nodes.clearBrush.disabled&&nodes.brushLayer.hidden&&!state.dirty);
  assert.ok(!nodes.repair.classList.contains("active"));
});


function plannedStudio(){
  const ui=studio(), {context,app,nodes}=ui;
  const requests=[];
  context.crypto={randomUUID:()=>"request-"+requests.length};
  context.URLSearchParams=URLSearchParams;
  context.fetch=async(url,opts)=>{
    const body=opts.body&&JSON.parse(opts.body);
    requests.push({url,body,method:opts.method||"GET"});
    const result=url==="/api/plan"?{
      action:body.action,plan_id:"plan",snapshot:"snapshot",
      provider:{backend:body.mode||body.backend,is_cloud:body.mode==="deepseek",
        endpoint_host:"api.example.test",max_calls:1,send_preview:[{ja:"昨日"}]},
      target_pages:[{name:"01.png",targets:[{}],selected:true,skipped:[]},
                    {name:"02.png",targets:[],selected:false,skipped:[{reason:"unprocessed"}]}]
    }:url.startsWith("/api/candidates?")?{candidates:context.items}:{ok:true,job_id:"job"};
    return {ok:true,json:async()=>result};
  };
  Object.assign(app.state,{pid:"book",nameNow:"01.png",pages:[{name:"01.png",status:"已完成"}],
    memoryState:{local:true,memory:{style:"自然口语"}}});
  app.poll=()=>{};
  app.refresh=async n=>{app.state.nameNow=n};
  const field=text=>nodes.fields.children.find(e=>e.textContent===text).children[0];
  return {...ui,requests,field};
}

test("CBZ 和 PDF 缺页需再次明确确认，PDF 显示有损提示",async()=>{
  for(const format of ["cbz","pdf"]){
    const {nodes,context,field,submit,app}=plannedStudio();
    const requests=[];
    context.fetch=async url=>{
      requests.push(url);
      if(!url.includes("partial=1"))return {ok:false,status:409,json:async()=>({missing:["03.png"]})};
      return {ok:true,headers:{get:()=> 'attachment; filename="book-partial.'+format+'"'},blob:async()=>({})};
    };
    app.downloadBlob=(b,f)=>{context.download=f};
    nodes.export.onclick();
    const select=field("导出格式");
    select.value=format;select.onchange();
    const partial=nodes.fields.children.at(-1);
    assert.equal(partial.hidden,true);
    if(format==="pdf")assert.match(nodes.fields.children.at(-2).textContent,/JPEG 有损编码/);
    await submit();
    assert.match(nodes.dialogError.textContent,/03\.png/);
    assert.equal(nodes.modal.open,true);
    assert.equal(partial.hidden,false);
    assert.equal(partial.children[0].checked,false);
    await submit();
    assert.ok(requests.every(u=>!u.includes("partial")));
    partial.children[0].checked=true;
    await submit();
    assert.equal(requests.at(-1),"/api/export?id=book&format="+format+"&partial=1");
    assert.equal(context.download,"book-partial."+format);
  }
});

function projectStudio(){
  const ui=plannedStudio(),{context,requests,app}=ui;
  app.state.pages=[{name:"01.png",revision:7},{name:"02.png",revision:3}];app.list=async()=>{};
  context.fetch=async(url,opts)=>{
    const body=opts.body&&JSON.parse(opts.body);
    if(body)requests.push({url,body});
    return {ok:true,json:async()=>({title:"漫画",meta_revision:5,manifest_revision:4,
      order:["01.png","02.png"],original_bytes:1,render_bytes:2,thumbnail_bytes:3,total_bytes:6,cleanable_versions:1})};
  };
  return ui;
}

test("项目改名绑定版本，项目与单页归档均须二次确认，重排提交全部页名",async()=>{
  const {nodes,context,requests,field,submit}=projectStudio();
  await nodes.projectSettings.onclick();
  field("项目名称").value="改名";
  await submit();
  assert.deepEqual(requests.shift(),{url:"/api/project/rename",body:{id:"book",title:"改名",meta_revision:5}});
  await nodes.pageDown.onclick();
  assert.deepEqual(requests.shift(),{url:"/api/pages/reorder",body:{id:"book",manifest_revision:4,order:["02.png","01.png"]}});
  for(const type of ["page","project"]){
    await nodes.projectSettings.onclick();
    const remove=type==="page"?nodes.pageDelete:nodes.fields.children.find(e=>e.className==="projectActions").children[2];
    let confirmations=0;
    context.confirm=()=>++confirmations===1;
    await remove.onclick();
    assert.equal(confirmations,2);
    assert.equal(requests.length,0);
    context.confirm=()=>true;
    await remove.onclick();
    assert.deepEqual(requests.shift(),{url:"/api/"+type+"/delete",body:type==="page"?
      {id:"book",name:"01.png",manifest_revision:4,revision:7}:{id:"book",meta_revision:5,confirmed:true}});
  }
});

test("词条导入先预览，逐条选择覆盖并使用词表版本",async()=>{
  const {context,app,field,nodes,requests,submit}=plannedStudio();
  const existing={zh:"原译",note:"",kind:"term"},incoming={...existing,zh:"新译"};
  context.state={revision:"r",memory:{style:"自然口语",pages:3,entries:{a:existing,b:existing}}};
  context.fetch=async(url,opts)=>{
    requests.push({url,body:JSON.parse(opts.body)});
    return {ok:true,json:async()=>({revision:"r",additions:{c:incoming},unchanged:[],
      conflicts:{a:{current:existing,incoming},b:{current:existing,incoming}}})};
  };
  app.state.memoryState=context.state;app.modals.importTerms();
  field("词表文件").files=[{size:400,text:async()=>JSON.stringify({entries:{a:incoming,b:incoming,c:incoming}})}];
  await submit();
  assert.equal(requests[0].url,"/api/terms/preview");
  const choices=nodes.fields.children.filter(e=>e.className?.includes("termDiff")).map(e=>e.children[0]);
  assert.deepEqual(choices.map(e=>e.checked),[false,false]);
  choices[1].checked=true;
  await submit();
  assert.equal(requests[1].url,"/api/memory");
  assert.equal(requests[1].body.revision,"r");
  assert.deepEqual(requests[1].body.memory.entries,{a:existing,b:incoming,c:incoming});
});

test("全书译名替换先展示原文与差异，只提交选中的替换项",async()=>{
  const {context,app,field,nodes,requests,submit}=plannedStudio();
  context.fetch=async(url,opts)=>{
    requests.push({url,body:JSON.parse(opts.body)});
    return {ok:true,json:async()=>({plan_id:"p",snapshot:"s",target_pages:[{name:"01.png",skipped:[],
      targets:[0,1].map(index=>({index,ja:"小林さん",old_zh:"小林",new_zh:"林君",target_id:"t"+index}))}]})};
  };
  app.modals.replaceTerms();
  field("日文原词").value="小林";
  field("原译名").value="小林";
  field("新译名").value="林君";
  await submit();
  assert.equal(requests[0].url,"/api/plan");
  assert.equal(requests[0].body.include_locked,false);
  const choices=nodes.fields.children.filter(e=>e.className?.includes("termDiff"));
  assert.match(choices[0].children[1].textContent,/小林さん\n小林 → 林君/);
  choices[0].children[0].checked=false;
  await submit();
  assert.deepEqual(requests[1],{url:"/api/apply",body:{id:"book",action:"replace",plan_id:"p",snapshot:"s",
    request_id:"request-1",target_ids:["t1"]}});
});

test("整本导入和工程恢复按二进制提交，仅 PDF 提供分辨率",async()=>{
  for(const format of ["pdf","cbz","backup"]){
    const {nodes,context,field,submit,app}=plannedStudio();
    const file={name:"comic."+format};
    let sent;
    app.list=async()=>{};
    context.fetch=async(url,opts)=>{sent={url,opts};return {ok:true,json:async()=>({id:"new"})}};
    nodes.import.onclick();
    const choice=field("导入类型");
    choice.value=format;choice.onchange();
    field("选择文件").files=[file];
    assert.equal(field("PDF 分辨率（72–300 DPI）").disabled,format!=="pdf");
    await submit();
    assert.equal(sent.opts.body,file);
    if(format==="backup")assert.equal(sent.url,"/api/project/restore");
    else assert.ok(sent.url.startsWith("/api/import?format="+format));
  }
});


test("本页精修展示发送预览，未勾选云端确认时不会启动任务",async()=>{
  const {nodes,field,requests,submit}=plannedStudio();
  nodes.refine.onclick();
  const mode=field("翻译服务");
  assert.ok(!mode.children.some(o=>o.value==="hybrid"));
  mode.value="deepseek";
  await submit();
  assert.deepEqual(requests,[{url:"/api/plan",method:"POST",
    body:{id:"book",name:"01.png",action:"refine",mode:"deepseek"}}]);
  assert.equal(nodes.modal.open,true);
  const fields=nodes.fields.children;
  assert.match(fields.map(e=>e.textContent).join(" "),/api\.example\.test/);
  assert.match(fields.find(e=>e.className==="sendPreview").textContent,/昨日/);
  const consent=fields.find(e=>e.className==="check").children[0];
  assert.equal(consent.checked,false);
  await submit();
  assert.match(nodes.dialogError.textContent,/确认发送至云端/);
  assert.equal(requests.length,1);
  consent.checked=true;
  await submit();
  assert.equal(requests[1].url,"/api/run");
  assert.deepEqual(requests[1].body.cloud_confirm,{plan_id:"plan",snapshot:"snapshot",confirmed:true,
    endpoint_host:"api.example.test",max_calls:1});
  assert.equal(nodes.modal.open,false);
});

test("批量精修和仅重绘均先预览，已完成页也能进入预览",async()=>{
  for(const action of ["refine","rerender"]){
    const {nodes,requests,field,submit}=plannedStudio();
    nodes.batch.onclick();
    const choice=field("处理范围");
    assert.ok(choice.children.some(opt=>opt.value===action));
    field("翻译服务").value="hybrid";
    choice.value=action;choice.onchange();
    await submit();
    assert.equal(requests.length,1);
    assert.deepEqual(requests[0].body,{id:"book",name:"",action,
      ...(action==="refine"?{mode:"openvino"}:{backend:"median"})});
    const summary=nodes.fields.children.find(e=>e.className==="planSummary");
    assert.match(summary.textContent,action==="refine"?/1 框/:/跳过 1 页/);
    await submit();
    assert.equal(requests[1].url,"/api/run");
    assert.equal(requests[1].body.action,action);
    assert.ok(requests[1].body.request_id);
    assert.ok(!requests[1].body.cloud_confirm);
  }
});

test("逐框对比只预选改善项，拦截项不可选，按页采纳后刷新",async()=>{
  const {nodes,app,context,requests,submit}=plannedStudio();
  context.items=["improved","needs_review","rejected","error"].map((status,index)=>({
    status,index,candidate_id:"c"+index,revision:7,name:"02.png",reason:"理由",
    ja:"昨日",old_zh:"昨天",candidate_zh:"昨日",old_issues:[{message:"待复核"}],new_issues:[]
  }));
  await app.modals.getCandidates("job");
  assert.equal(requests[0].url,"/api/candidates?id=book&job_id=job");
  const cards=nodes.fields.children.at(-1).children;
  const inputs=cards.map(c=>c.children[0].children[0]);
  assert.deepEqual(inputs.map(i=>i.checked),[true,false,false,false]);
  assert.deepEqual(inputs.map(i=>i.disabled),[false,false,true,true]);
  assert.equal(cards[0].children[1].children.length,3);
  inputs[1].checked=true;
  await submit();
  assert.deepEqual(requests[1],{url:"/api/apply",method:"POST",body:{
    id:"book",job_id:"job",name:"02.png",revision:7,candidate_ids:["c0","c1"],request_id:"request-1"
  }});
  assert.equal(app.state.nameNow,"02.png");
});


test("单页与批量仅在本地路径有效时默认选择 OpenVINO，否则选离线 Ollama",()=>{
  for(const action of ["translate","auto"]){
    for(const local of [true,false,undefined,"false"]){
      const {nodes,app,context}=studio();
      context.memo={local,memory:{style:"自然口语",pages:3},mode:"hybrid"};
      app.state.memoryState=context.memo;app.state.pages=[{name:"a",status:"待识别"}];app.modals.run(action);
      const field=nodes.fields.children.find(el=>el.textContent==="翻译服务");
      assert.equal(field.children[0].value,local===true?"openvino":"qwen_offline");
      const cloudOpt=field.children[0].children.find(opt=>opt.value==="deepseek");
      assert.match(cloudOpt.text||cloudOpt.textContent,/OpenAI 兼容/);
      const ocrField=nodes.fields.children.find(el=>el.textContent==="文字识别");
      if(ocrField){
        const vlmOpt=ocrField.children[0].children.find(opt=>opt.value==="vlm");
        assert.match(vlmOpt.text||vlmOpt.textContent,/手写体/);
      }
      const help=nodes.fields.children.find(el=>el.className==="note");
      assert.match(help.textContent,/ai\/config\.json/);
    }
  }
});

test("提交失败时替换固定错误提示，重新打开时清空",async()=>{
  const {nodes,app,submit}=studio();
  assert.match(html,/id="fields"><\/div>\s*<div id="dialogError" role="alert"><\/div>\s*<div class="actions">/);
  assert.match(read("style.css"),/#dialogError\{[^}]*flex:none/);
  let attempt=0;app.modals.modal("编辑","提交",()=>{throw Error(String(++attempt))});app.modals.note("列表");
  for (const msg of ["1","2"]) {
    await submit();
    assert.equal(nodes.dialogError.textContent,msg);
    assert.equal(nodes.modal.open,true);
    assert.equal(nodes.submit.disabled,false);
    assert.equal(nodes.fields.children.length,1);
  }
  nodes.close.onclick();
  app.modals.modal("环境","关闭");
  assert.equal(nodes.dialogError.textContent,"");
});

test("修改原文、译文或保留选项后切框，旧复核提示不再出现",()=>{
  const {nodes,app}=studio();
  for (const key of ["ja","zh","keep"]) {
    app.state.page={width:80,height:80,blocks:[0,1].map(i=>({bbox:[0,0,10,10],ja:"昨日",zh:"昨天",translation_review:["旧提示"]}))};app.editor.inspect();
    assert.equal(nodes.qaPanel.hidden,false);
    nodes[key].value="更新";
    nodes[key].checked=true;
    nodes[key].oninput();
    assert.equal(app.state.page.blocks[0].translation_review.length,0);
    nodes.tabs.children[1].onclick();
    assert.equal(nodes.qaPanel.hidden,false);
    nodes.tabs.children[0].onclick();
    assert.equal(nodes.qaReason.textContent,"");
    assert.equal(nodes.qaPanel.hidden,true);
  }
});

test("手动编辑译文自动保护，可显式解锁，下一次编辑重新保护",()=>{
  const {nodes,app}=studio();
  app.state.page={width:80,height:80,blocks:[{bbox:[0,0,10,10],ja:"昨日",zh:"昨天",locked:false}]};app.editor.inspect();
  assert.equal(nodes.locked.checked,false);
  nodes.zh.value="昨日";
  nodes.zh.oninput();
  assert.equal(nodes.locked.checked,true);
  nodes.locked.checked=false;
  nodes.locked.onchange();
  assert.equal(app.state.page.blocks[0].unlock,true);
  nodes.zh.value="就在昨天";
  nodes.zh.oninput();
  assert.equal(app.state.page.blocks[0].locked,true);
  assert.equal(app.state.page.blocks[0].unlock,undefined);
});

test("全书清理经两次确认，只提交当前项目和页面版本快照",async()=>{
  const {context,nodes,app,submit}=studio();
  const sent=[];
  context.fetch=async (url,opts)=>{
    sent.push([url,opts.method,JSON.parse(opts.body)]);
    return {ok:true,json:async()=>1};
  };
  app.state.pid="book";app.state.pages=[{name:"a",revision:2},{name:"b",revision:0}];app.controls();
  assert.equal(nodes.pruneProject.disabled,false);
  context.confirm=()=>false;
  nodes.pruneProject.onclick();
  assert.equal(nodes.modal.open,true);
  await submit();
  assert.equal(sent.length,0);
  context.confirm=()=>true;
  nodes.pruneProject.onclick();
  app.state.pages[0].revision=3;
  assert.equal(sent.length,0);
  await submit();
  assert.deepEqual(sent,[["/api/prune-project","POST",{id:"book",revisions:{a:2,b:0}}]]);
});

test("字体库按接口顺序加载，自动选项和缺失字体可回显",async()=>{
  const {context,nodes,app,state}=workbench();
  context.fetch=async(url,opts)=>{
    assert.equal(url,"/api/fonts");assert.equal(opts.body,undefined);
    return {ok:true,json:async()=>({fonts:[{id:"A.ttc",label:"正文"},{id:"B.otf",label:"大标题"}]})};
  };
  await app.editor.loadFonts();
  assert.deepEqual(nodes.font.children.map(o=>[o.text,o.value]),[["自动",""],["正文","A.ttc"],["大标题","B.otf"]]);
  nodes.font.value="B.otf";nodes.font.onchange();
  assert.equal(state.page.blocks[0].font,"B.otf");assert.ok(state.dirty);
  nodes.undo.onclick();assert.equal(nodes.font.value,"");assert.equal(state.dirty,false);
  nodes.redo.onclick();assert.equal(nodes.font.value,"B.otf");
  state.page.blocks[0].font="旧字体.ttf";app.editor.inspect();
  assert.match(nodes.font.children.at(-1).text,/缺失/);
  assert.equal(nodes.font.value,"旧字体.ttf");
});

test("角度以选框中心旋转，双栏联动，切换、归零与撤销不改原始坐标",()=>{
  const {nodes,state,app,drag}=workbench();
  nodes.angle.value="-42.5";nodes.angle.oninput();
  assert.equal(state.page.blocks[0].angle,-42.5);
  assert.equal(nodes.boxes.children[0].style.transform,"rotate(-42.5deg)");
  assert.equal(nodes.highlight.style.transform,"rotate(-42.5deg)");
  app.editor.select(1);assert.equal(nodes.highlight.style.transform,"");
  app.editor.select(0);nodes.resetAngle.onclick();
  assert.equal(nodes.highlight.style.transform,"");assert.equal(state.dirty,false);
  nodes.undo.onclick();assert.equal(nodes.highlight.style.transform,"rotate(-42.5deg)");
  assert.deepEqual(state.page.blocks[0].bbox,[50,60,150,120]);
  drag(nodes.boxes.children[0].children.at(-1),[157,78],[167,98]);
  assert.deepEqual(state.page.blocks[0].bbox,[50,60,160,140]);
});

test("吸管与画框和两种画笔互斥，空格、中键优先平移，Esc 取消",()=>{
  const {nodes,app,key,state,context,drag}=workbench();
  const pick=nodes.text_color_pick;
  for(const tool of [nodes.draw,nodes.repair,nodes.restore]){
    tool.onclick();assert.ok(tool.classList.contains("active"));
    pick.onclick();assert.ok(app.canvas.picking);
    assert.equal(tool.classList.contains("active"),false);
    tool.onclick();assert.equal(app.canvas.picking,false);
    assert.equal(pick["aria-pressed"],"false");key("Escape");
  }
  pick.onclick();nodes.stroke_color_pick.onclick();
  assert.equal(pick["aria-pressed"],"false");
  key(" ");drag(nodes.paper,[100,100],[130,120]);context.document.onkeyup({key:" "});
  drag(nodes.paper,[130,120],[160,140],{button:1});
  assert.ok(app.canvas.camera.cx<.4);
  assert.equal(nodes.stroke_color_pick["aria-pressed"],"true");
  assert.equal(state.dirty,false);key("Escape");
  assert.equal(app.canvas.picking,false);assert.equal(nodes.undo.disabled,true);
});

test("25% 和 400% 平移后吸管读取原图单像素，三种取色可撤销、重做和清除",()=>{
  const {nodes,app,context,state,drag}=workbench();
  const create=context.document.createElement;
  const calls=[];
  Object.assign(nodes.source,{naturalWidth:400,naturalHeight:500,complete:true});
  context.document.createElement=tag=>tag!=="canvas"?create(tag):{
    getContext(mode){
      assert.equal(mode,"2d");assert.equal(this.width,1);assert.equal(this.height,1);
      return {drawImage(source,...args){assert.equal(source,nodes.source);calls.push(args)},
        getImageData(...args){
          assert.deepEqual(args,[0,0,1,1]);return {data:new Uint8ClampedArray([0,10,239,255])};
        }};
    }
  };
  for(const [id,zoom] of [["text_color",.25],["stroke_color",4],["plate_color",1.5]]){
    Object.assign(app.canvas.camera,{zoom,cx:.4,cy:.35});app.canvas.layout();
    const point=[200+13.9*zoom,250+22.55*zoom];
    nodes[id+"_pick"].onclick();drag(nodes.paper,point,point);
    assert.deepEqual(calls.at(-1),[173,197,1,1,0,0,1,1]);
    assert.equal(state.page.blocks[0][id],"#000aef");
    assert.equal(nodes[id].value,"#000aef");assert.match(nodes.toast.textContent,/#000aef/);
    assert.equal(app.canvas.picking,false);assert.ok(state.dirty);
    nodes.undo.onclick();assert.equal(state.dirty,false);assert.equal(nodes[id+"_value"].textContent,"自动");
    nodes.redo.onclick();assert.equal(state.page.blocks[0][id],"#000aef");
    nodes[id+"_clear"].onclick();assert.equal(state.dirty,false);
  }
});

test("封面样式完整保存、固定零描边不丢失，历史恢复后控件和预览一致",async()=>{
  const {nodes,context,app,state,makePage}=workbench();
  const style={font:"B.otf",angle:38,cover_mode:true,stroke_width:0,stroke_ratio:.19,
               plate_color:"#445566",stroke_color:"#112233",text_color:"#ffcc55"};
  for(const [id,value] of Object.entries(style)){
    if(typeof value==="boolean")nodes[id].checked=value;
    else nodes[id].value=String(value);
    if(typeof value==="number")nodes[id].oninput();else nodes[id].onchange();
  }
  let saved;
  context.fetch=async(url,opts)=>{
    const q=JSON.parse(opts.body);
    if(url==="/api/save"){
      saved=q.blocks;
      for(const [k,v] of Object.entries(style))assert.equal(saved[0][k],v);
      assert.equal(saved[1].angle,undefined);
    }else{assert.equal(url,"/api/restore");assert.equal(q.version,1)}
    return {ok:true,json:async()=>({...makePage(),revision:q.revision+1,blocks:structuredClone(saved)})};
  };
  await app.save();assert.equal(state.dirty,false);
  nodes.resetAngle.onclick();nodes.plate_color_clear.onclick();
  nodes.cover_mode.checked=false;nodes.cover_mode.onchange();
  await app.save(1);
  assert.equal(nodes.cover_mode.checked,true);assert.equal(nodes.highlight.style.transform,"rotate(38deg)");
  for(const [k,v] of Object.entries(style))if(k!=="cover_mode")assert.equal(String(nodes[k].value),String(v));
  assert.equal(state.dirty,false);assert.equal(nodes.undo.disabled,true);
});

test("导出支持自定义页码范围与黑白灰度模式，并拦截非法范围",async()=>{
  const {nodes,context,app,submit}=studio();
  app.state.pid="book";
  app.state.pages=[
    {name:"01.png",status:"已完成"},{name:"02.png",status:"已完成"},{name:"03.png",status:"已完成"}
  ];
  const requests=[];
  context.fetch=async(url)=>{
    requests.push(url);
    return {ok:true,status:200,headers:new Headers({"Content-Disposition":'attachment; filename="manga-cn-p2-3-bw.pdf"'}),blob:async()=>new Blob(["pdf"])};
  };
  nodes.export.onclick();
  const format=nodes.fields.children[0].children[0];
  const scope=nodes.fields.children[1].children[0];
  const rangeRow=nodes.fields.children[2];
  const startIn=rangeRow.children[0].children[0],endIn=rangeRow.children[1].children[0];
  const bw=nodes.fields.children[3].children[0];
  assert.equal(rangeRow.hidden,true);
  format.value="pdf";format.onchange();
  scope.value="range";scope.onchange();
  assert.equal(rangeRow.hidden,false);
  startIn.value="3";endIn.value="2";startIn.oninput();
  await submit();
  assert.match(nodes.dialogError.textContent,/页码范围无效/);
  startIn.value="2";endIn.value="3";endIn.oninput();
  bw.checked=true;bw.onchange();
  await submit();
  assert.equal(requests.at(-1),"/api/export?id=book&format=pdf&start=2&end=3&grayscale=1");
});

test("选中文字框自动显示当前渲染字号，字重支持自动、普通、加粗三态",()=>{
  const {nodes,app}=studio();
  app.state.page={width:100,height:100,blocks:[
    {bbox:[0,0,40,60],ja:"すごい！",zh:"太厉害了！",direction:"auto",fixed_size:0,rendered_size:32,size:30,fill:"auto",bold:false,keep:false},
    {bbox:[40,0,90,60],ja:"静か",zh:"安静",direction:"auto",fixed_size:26,rendered_size:26,size:26,fill:"auto",bold:false,weight:"regular",keep:false}
  ]};
  app.editor.inspect();
  assert.equal(nodes.sizeNow.textContent,"当前 32 px");
  assert.equal(nodes.bold.value,"0");
  nodes.bold.value="regular";nodes.bold.oninput();
  assert.equal(app.state.page.blocks[0].weight,"regular");
  assert.equal(app.state.page.blocks[0].bold,false);
  nodes.bold.value="1";nodes.bold.oninput();
  assert.equal(app.state.page.blocks[0].bold,true);
  assert.equal(app.state.page.blocks[0].weight,undefined);
  app.editor.select(1);
  assert.equal(nodes.sizeNow.textContent,"固定 26 px");
  assert.equal(nodes.bold.value,"regular");
});
