// Dialog state is local to a single Studio window. Only the opening action may close it.
export function createModals(ui){
  const {$,state,element,env,params,statusOK,allow,candidateKey,toast,api}=ui;
  const {document,Option,localStorage}=env;
  const confirm=message=>env.confirm(message);
  let dialogAction,serial=0,submitting=false;
  function note(text){$("fields").append(element("p",text,"note"))}
  function modal(title,submit,action){
    serial++;
    $("dialogError").textContent="";
    $("modal").classList.remove("memoryDialog","compareDialog");
    $("fields").replaceChildren();$("title").textContent=title;
    $("submit").textContent=submit;dialogAction=action;
    if(!$("modal").open)$("modal").showModal();
  }
  $("close").onclick=()=>{if(!submitting)$("modal").close()};
  $("modal").oncancel=e=>{if(submitting)e.preventDefault()};
  $("form").onsubmit=async e=>{
    e.preventDefault();
    if(submitting)return;
    const opened=serial,action=dialogAction;
    submitting=$("submit").disabled=$("close").disabled=true;
    $("dialogError").textContent="";
    try{
      await action?.();
      if(opened===serial&&action===dialogAction)$("modal").close();
    }catch(err){
      if(opened===serial)$("dialogError").textContent=err.message;
    }finally{
      submitting=$("submit").disabled=$("close").disabled=false;
    }
  };
  function choose(label,options,selected){
    let l=element("label",label),s=document.createElement("select");
    for(const [v,t] of options)s.add(new Option(t,v,false,v===selected));
    l.append(s);$("fields").append(l);s.field=l;return s;
  }

  $("pruneProject").onclick=()=>{
    if(state.busy||!state.pid)return;
    const bookId=state.pid;
    const revisions=Object.fromEntries(state.pages.map(p=>[p.name,p.revision]));
    modal("清理全书旧版本","清理旧版本",async()=>{
      if(!confirm("确定永久删除本书所有页面的旧译图和历史记录？此操作无法撤销。"))return;
      const count=await api("prune-project",{id:bookId,revisions});
      toast("全书已清理 "+count+" 个旧版本");
    });
    note("仅清理当前项目的 "+state.pages.length+" 页。每页的原图和最新保存版本都会保留，未保存的编辑内容不会改变。");
  };
  $("history").onclick=async()=>{
    const current=state.page;
    const versions=await api("history?"+params({name:state.nameNow}));
    if(current!==state.page||state.busy)return;
    if(!versions.length)return toast("本页暂无更早的保存版本");
    modal("恢复页面","恢复并另存新版本",()=>ui.save(Number(v.value)));
    const v=choose("历史版本",versions.map(i=>[String(i),"版本 "+i]));
    note("恢复会替换当前编辑内容，已有的保存版本仍会保留。");
    const prune=element("button","清理本页旧版本","quiet");
    prune.type="button";
    prune.onclick=async()=>{
      if(!confirm("永久删除本页的 "+versions.length+" 个旧版本？保留当前已保存版本和原图。"))return;
      try{
        const count=await api("prune",{id:state.pid,name:state.nameNow,revision:current.revision});
        $("modal").close();toast("已清理 "+count+" 个旧版本");
      }catch(err){$("dialogError").textContent=err.message}
    };
    $("fields").append(prune);
  };
  function inputField(text,value="",type="text"){
    const label=element("label",text),input=element("input","");
    input.type=type;input.value=value;label.append(input);$("fields").append(label);
    input.field=label;return input;
  }
  function actionBar(actions){
    const bar=element("div","","projectActions");
    for(const [text,fn,cls] of actions){
      const button=element("button",text,cls||"quiet");button.type="button";button.onclick=fn;bar.append(button);
    }
    $("fields").append(bar);
  }
  function upload(add){
    if(!allow())return;
    modal(add?"添加页面":"导入漫画","导入",async()=>{
      const f=files.files[0];
      if(!f)throw Error("请先选择文件");
      if(kind&&kind.value!=="images"){
        const restore=kind.value==="backup";
        const format=kind.value==="pdf"?"pdf":f.name.toLowerCase().endsWith(".zip")?"zip":"cbz";
        const query=new URLSearchParams({format,title:title.value.trim()||f.name.slice(0,80)});
        if(format==="pdf")query.set("dpi",dpi.value);
        const data=await api(restore?"project/restore":"import?"+query,f,true);
        await ui.list(data.id);return;
      }
      const target=add?state.pid:(await api("new",{title:title.value})).id,errors=[];
      let i=0;
      for(const image of files.files){
        $("submit").textContent="正在导入 "+(++i)+" / "+files.files.length;
        try{await api("upload?"+params({id:target,name:image.name}),image,true)}
        catch(e){errors.push(image.name+" · "+e.message)}
      }
      await ui.list(target);if(errors.length)toast(errors.slice(0,4).join("\n"));
    });
    const kind=add?null:choose("导入类型",[["images","散图（JPG / PNG / WebP）"],["cbz","CBZ / ZIP 漫画包"],
      ["pdf","PDF 文件"],["backup","恢复工程包（.mcn.zip）"]],"images");
    const title=add?null:inputField("项目名称");
    if(title)title.maxLength=80;
    const dpi=add?null:inputField("PDF 分辨率（72–300 DPI）","150","number");
    if(dpi){dpi.min=72;dpi.max=300}
    const files=inputField("选择文件","","file");
    const hint=element("p","","note");$("fields").append(hint);
    function update(){
      const v=kind?.value||"images";
      files.value="";files.multiple=v==="images";
      files.accept={images:"image/jpeg,image/png,image/webp",cbz:".cbz,.zip",pdf:".pdf",backup:".mcn.zip"}[v];
      if(dpi){dpi.field.hidden=v!=="pdf";dpi.disabled=v!=="pdf";title.field.hidden=v==="backup"}
      hint.textContent={images:"支持多选。散图按文件名排序，已有自定义页序时追加到末尾。",
        cbz:"仅接受图片，按完整路径自然排序。最多 1000 页、上传 1 GiB、解压 4 GiB。",
        pdf:"使用本机可选组件 pypdfium2 逐页转换，不支持加密 PDF。",
        backup:"恢复到独立的新项目，不会覆盖原项目。"}[v];
    }
    if(kind)kind.onchange=update;
    update();
  }
  $("import").onclick=()=>upload(false);$("append").onclick=()=>upload(true);
  $("export").onclick=()=>{
    if(state.dirty)return toast("请先保存本页修改");
    const total=state.pages.length;
    const ready=state.pages.filter(p=>statusOK(p.status)).length;
    if(!ready)return toast("请先保存并完成至少一页");
    modal("导出中文版","下载",async()=>{
      const query=new URLSearchParams({id:state.pid,format:format.value});
      if(scope.value==="range"){
        const s=Number(startPage.value),e=Number(endPage.value);
        if(!Number.isInteger(s)||!Number.isInteger(e)||s<1||e>total||s>e){
          throw Error("页码范围无效，请输入 1 至 "+total+" 之间的有效起止页");
        }
        query.set("start",String(s));
        query.set("end",String(e));
      }
      if(grayscale.input.checked)query.set("grayscale","1");
      if(!partial.label.hidden&&partial.input.checked)query.set("partial","1");
      try{
        const result=await ui.client.download("export?"+query);
        ui.downloadBlob(result.blob,result.file||"manga-cn."+format.value);
      }catch(error){
        if(error.status===409&&error.missing){
          partial.label.hidden=false;partial.input.checked=false;
          throw Error("未完成页面 · "+error.missing.join("、")+"\n请先完成这些页面，或明确选择部分导出。");
        }
        throw error;
      }
    });
    const format=choose("导出格式",[["zip","PNG ZIP · 无损，含清单"],["cbz","CBZ 漫画包 · 无损"],
      ["pdf","PDF · JPEG 有损编码"]],"zip");
    const scope=choose("导出范围",[["all","全部导出（共 "+total+" 页）"],["range","导出指定页数（自定义起止页）"]],"all");
    const rangeRow=element("div","","grid");
    const startLabel=element("label","起始页（第几页）"),startPage=element("input");
    startPage.type="number";startPage.min=1;startPage.max=total;startPage.value="1";
    startLabel.append(startPage);
    const endLabel=element("label","结束页（第几页）"),endPage=element("input");
    endPage.type="number";endPage.min=1;endPage.max=total;endPage.value=String(total);
    endLabel.append(endPage);
    rangeRow.append(startLabel,endLabel);
    const grayscale=checkField("黑白导出（灰度模式，类似黑白打印机）");
    const desc=element("p","","note"),partial=checkField("仍导出部分页面");
    $("fields").append(rangeRow,grayscale.label,desc,partial.label);
    function updateExport(){
      $("dialogError").textContent="";partial.label.hidden=true;partial.input.checked=false;
      const isRange=scope.value==="range";
      rangeRow.hidden=!isRange;
      startPage.disabled=!isRange;endPage.disabled=!isRange;
      let slice=state.pages,rangeText="全部 "+total+" 页";
      if(isRange){
        const s=Number(startPage.value),e=Number(endPage.value);
        if(Number.isInteger(s)&&Number.isInteger(e)&&s>=1&&e<=total&&s<=e){
          slice=state.pages.slice(s-1,e);
          rangeText="第 "+s+"–"+e+" 页（共 "+slice.length+" 页）";
        }else{
          rangeText="页码范围待修正（有效范围 1–"+total+"）";
        }
      }
      const sliceReady=slice.filter(p=>statusOK(p.status)).length;
      desc.textContent="当前范围："+rangeText+"，已完成 "+sliceReady+" / "+slice.length+" 页。"+
        (format.value==="zip"?"跳过未完成页。":"默认要求所选页全部完成。")+
        (grayscale.input.checked?"\n将转换为黑白灰度图像导出。":"")+
        (format.value==="pdf"?"\nPDF 导出采用 JPEG 有损编码，无损成品请选择 PNG ZIP 或 CBZ。":"");
    }
    format.onchange=updateExport;
    scope.onchange=updateExport;
    startPage.oninput=updateExport;
    endPage.oninput=updateExport;
    grayscale.input.onchange=updateExport;
    updateExport();
  };
  const stats=()=>api("project/stats?"+new URLSearchParams({id:state.pid}));
  $("projectSettings").onclick=async()=>{
    if(state.dirty)return toast("请先保存本页修改");
    const id=state.pid,s=await stats();
    if(id!==state.pid)return;
    modal("项目设置","保存名称",async()=>{
      await api("project/rename",{id,title:title.value,meta_revision:s.meta_revision});
      await ui.list(id);
    });
    const title=inputField("项目名称",s.title);title.maxLength=80;
    const size=n=>(n/1048576).toFixed(2)+" MiB";
    note("总占用 "+size(s.total_bytes)+"\n原图 "+size(s.original_bytes)+" · 译图 "+size(s.render_bytes)+
      " · 缩略图 "+size(s.thumbnail_bytes)+"\n可清理旧版本 "+s.cleanable_versions+" 个");
    actionBar([["清理全书旧版本",$("pruneProject").onclick],
      ["导出可编辑工程包",()=>{env.location.href="/api/project/backup?"+new URLSearchParams({id})}],
      ["归档删除项目",()=>{
        if(!confirm("将「"+s.title+"」和全部页面移入归档？")||!confirm("再次确认移出项目列表？"))return;
        return api("project/delete",{id,meta_revision:s.meta_revision,confirmed:true}).then(async()=>{
          $("modal").close();await ui.list("");toast("项目已移入工作区 .trash 目录");
        });
      },"quiet danger"]]);
    note("工程包含原图、编辑框、词表和当前译图，不含旧版本。归档删除会保留本地文件。");
  };
  async function managePage(step){
    if(state.dirty||state.busy)return toast("请先保存修改并等待任务完成");
    const id=state.pid,name=state.nameNow,order=state.pages.map(p=>p.name),i=order.indexOf(name);
    if(i<0)return;
    const revision=state.pages[i].revision,s=await stats();
    if(id!==state.pid||state.nameNow!==name)return;
    if(JSON.stringify(s.order)!==JSON.stringify(order))return toast("页序已变更，请刷新后重试");
    const payload={id,manifest_revision:s.manifest_revision};
    if(step){
      if(!order[i+step])return;
      [order[i],order[i+step]]=[order[i+step],name];
      await api("pages/reorder",{...payload,order});await ui.refresh(name);
    }else{
      if(!confirm("将当前页 "+name+" 及其历史版本移入项目归档？")||!confirm("确认从书中移除此页？"))return;
      await api("page/delete",{...payload,name,revision});
      await ui.refresh(order[i+1]||order[i-1]||"");toast("该页已归档");
    }
  }
  $("pageUp").onclick=()=>managePage(-1);
  $("pageDown").onclick=()=>managePage(1);
  $("pageDelete").onclick=()=>managePage(0);
  $("system").onclick=async()=>{
    modal("本机环境","关闭");note("正在检查本机组件…");
    const data=await api("env");
    if($("title").textContent!=="本机环境")return;
    $("fields").replaceChildren();
    for(const [k,v] of Object.entries(data)){let row=element("div",k,"row");row.append(element("span",v));$("fields").append(row)}
    note("手动校对与快速渲染无需翻译服务。模型配置和安装说明见项目 README.md。");
  };
  function importTerms(){
    modal("导入已确认词条","预览冲突",async()=>{
      const file=files.files[0];
      if(!file||file.size>2097152)throw Error("请选择 2 MiB 以内的 JSON 词表");
      const data=JSON.parse(await file.text());
      const result=await api("terms/preview",{id:state.pid,entries:data.entries||data});
      if(result.revision!==state.memoryState.revision)throw Error("词表已变化，请刷新后重试");
      termConflicts(result);
    });
    const files=inputField("词表文件","","file");files.accept=".json";
  }
  function termConflicts(result){
    const choices=new Map();
    modal("核对导入词条","合并词条",async()=>{
      const entries={...state.memoryState.memory.entries,...result.additions};
      for(const [word,box] of choices)if(box.checked)entries[word]=result.conflicts[word].incoming;
      await api("memory",{id:state.pid,revision:result.revision,memory:{...state.memoryState.memory,entries}});
      await ui.refresh();toast("词表已更新");
    });
    note("新增 "+Object.keys(result.additions).length+" 条 · 不变 "+result.unchanged.length+
      " 条 · 冲突 "+Object.keys(result.conflicts).length+" 条。冲突默认保留现有词条。");
    const describe=v=>v.zh+" · "+(v.kind==="term"?"术语":"角色")+(v.note?" · "+v.note:"");
    for(const [word,value] of Object.entries(result.additions))note(word+" → "+describe(value));
    for(const [word,{current,incoming}] of Object.entries(result.conflicts)){
      const field=checkField(word+"　采用导入\n现有　"+describe(current)+"\n导入　"+describe(incoming));
      field.label.className+=" termDiff";choices.set(word,field.input);$("fields").append(field.label);
    }
  }
  function replaceTerms(){
    modal("全局替换译名","预览逐框差异",async()=>{
      const plan=await api("plan",{id:state.pid,action:"replace",src_term:src.value,old_zh:old.value,
        new_zh:next.value,include_locked:locked.input.checked});
      replacePreview(plan);
    });
    const src=inputField("日文原词"),old=inputField("原译名"),next=inputField("新译名");
    const locked=checkField("同时检查手工保护框");$("fields").append(locked.label);
    note("仅替换原文命中原词且译文包含旧译名的框。保留原文的框会跳过。");
  }
  function replacePreview(plan){
    const checks=new Map(),skipped=new Map();
    let request;
    modal("逐框确认译名替换","应用选中项",async()=>{
      const ids=[...checks].filter(([,v])=>v.checked).map(([id])=>id);
      if(!request||JSON.stringify(ids)!==JSON.stringify(request.target_ids)){
        request={id:state.pid,action:"replace",plan_id:plan.plan_id,snapshot:plan.snapshot,target_ids:ids,
                 request_id:env.crypto.randomUUID()};
      }
      const result=await api("apply",request);
      await ui.refresh();toast("已替换 "+result.changed+" 框");
    });
    $("modal").classList.add("memoryDialog");
    note("同页合并成一个新版本。已修改的译文会自动保护，原词表保持不变。");
    for(const p of plan.target_pages){
      for(const s of p.skipped)skipped.set(s.reason,(skipped.get(s.reason)||0)+1);
      for(const b of p.targets){
        const field=checkField(p.name+" · 第 "+(b.index+1)+" 框"+(b.locked?" · 保护中":"")+
          "\n"+b.ja+"\n"+b.old_zh+" → "+b.new_zh,!b.locked);
        field.label.className+=" termDiff";checks.set(b.target_id,field.input);$("fields").append(field.label);
      }
    }
    note("可替换 "+checks.size+" 框。"+[...skipped].map(([k,n])=>(skipLabels[k]||k)+" "+n).join(" · "));
  }


  $("memory").onclick=()=>{
    if(state.dirty)return toast("请先保存本页修改");
    const {memory,revision,styles}=state.memoryState;
    const bookId=state.pid, index=state.sel;
    modal("本书翻译记忆","保存设置",async()=>{
      const entries=Object.create(null);
      for(const row of rows.children){
        const [src,zh,remark]=Array.from(row.querySelectorAll("input"),x=>x.value.trim());
        if(!src&&!zh&&!remark)continue;
        if(!src||!zh)throw Error("请补齐原词和译名，或移除这一行");
        if(Object.hasOwn(entries,src))throw Error("原词重复 · "+src);
        entries[src]={kind:row.querySelector("select").value,zh,note:remark,auto:row.dataset.auto==="yes"};
      }
      await api("memory",{id:bookId,revision,memory:{style:style.value,pages:Number(depth.value),entries}});
      await ui.refresh();state.sel=Math.min(index,Math.max(0,(state.page?.blocks.length||0)-1));ui.editor.inspect();
      toast("设置已保存，已按新词表复核本书。已有译文保持原样。");
    });
    $("modal").classList.add("memoryDialog");
    const style=choose("翻译风格",styles.map(s=>[s,s]),memory.style);
    const depth=choose("参考前文",Array.from({length:6},(_,i)=>[String(i),i?"前 "+i+" 页":"关闭跨页参考"]),String(memory.pages));
    const settings=element("div","","grid");
    settings.append(style.parentNode,depth.parentNode);$("fields").append(settings);
    let editing=false;
    const saved=fn=>()=>{if(!editing||confirm("离开会放弃尚未保存的词表修改，继续？"))fn()};
    actionBar([["导出已确认词条",()=>{env.location.href="/api/terms/export?"+new URLSearchParams({id:bookId})}],
      ["导入词条",saved(importTerms)],["全局替换译名",saved(replaceTerms)]]);
    note("仅参考本书已保存的日中对白。重新翻译时使用新风格，不会改写已保存的译文。");
    const bar=element("div","","memoryBar"),count=element("strong","");
    const search=element("input","");search.placeholder="搜索人名或术语";search.setAttribute("aria-label",search.placeholder);
    const add=element("button","＋ 添加");add.type="button";
    bar.append(count,search,add);
    const rows=element("div","","entries"),empty=element("p","翻译时会自动收录模型提取的人名和专有名词，也可以先添加常用译名。","note");
    $("fields").append(bar,rows,empty);
    function filter(){
      const q=search.value.toLowerCase().trim();
      let people=0;
      for(const row of rows.children){
        if(row.querySelector("select").value==="character")people++;
        row.hidden=!Array.from(row.querySelectorAll("input")).some(i=>i.value.toLowerCase().includes(q));
      }
      empty.hidden=!!rows.children.length;
      count.textContent="角色 "+people+" · 术语 "+(rows.children.length-people);
    }
    function append(src="",v={kind:"character",zh:"",note:""}){
      const row=element("div","","entry");
      const kind=element("select","");
      kind.setAttribute("aria-label","词条类型");
      kind.add(new Option("角色","character"));kind.add(new Option("术语","term"));kind.value=v.kind;
      const remove=element("button","移除","quiet");remove.type="button";
      remove.onclick=()=>{row.remove();filter()};
      row.append(kind);
      for(const [value,placeholder,len] of [[src,"日文原词",60],[v.zh,"固定译名",60],[v.note,"备注 · 称呼、关系、说话语气或用法",160]]){
        const input=element("input","");input.value=value;input.placeholder=placeholder;
        input.setAttribute("aria-label",placeholder);input.maxLength=len;row.append(input);
      }
      const badge=element("small","");
      row.dataset.auto=v.auto?"yes":"no";row.append(badge,remove);rows.append(row);
      function updateBadge(){
        const candidate=row.dataset.auto==="yes" && kind.value==="character";
        badge.textContent=row.dataset.auto==="yes"?"自动收录":"已指定";
        if(!candidate)return;
        const approve=element("button","确认译名","quiet");
        approve.type="button";
        approve.title="点击并保存设置后，按此固定译名翻译";
        approve.onclick=()=>{row.dataset.auto="no";updateBadge()};
        badge.replaceChildren(approve);
      }
      row.oninput=e=>{
        if(e.target===kind || kind.value!=="character"){
          row.dataset.auto="no";updateBadge();
        }
      };
      kind.onchange=filter;
      updateBadge();
      return row;
    }
    Object.entries(memory.entries).forEach(([k,v])=>append(k,v));
    settings.onchange=()=>{editing=true};
    rows.oninput=rows.onchange=()=>{editing=true};
    rows.onclick=e=>{if(e.target.closest?.("button"))editing=true};
    search.oninput=filter;
    add.onclick=()=>{search.value="";const row=append();filter();row.querySelector("input").focus()};
    filter();
    note("自动提取的角色只参考姓名写法。请核对身份和称呼，点击「确认译名」并保存后才会固定。已有译文保留并重新检查。选择云端翻译时，相关备注也会发给服务。");
  };
  const skipLabels={keep:"保留原文",empty_zh:"缺译文",ocr_unreviewed:"原文待核对",checked:"已核对",
    source_miss:"原文未命中",translation_miss:"不含旧译名",too_long:"超长",
    locked:"保护中",clean:"无需精修",max_calls:"超出预算",render_up_to_date:"成图已是最新",unprocessed:"尚未处理"};
  const engineLabels={openvino:"本机 OpenVINO",qwen_offline:"本机 Ollama",deepseek:"云端 API（OpenAI 兼容）",median:"快速擦除",lama:"LaMa 修复"};
  const candidateLabels={improved:"已改善",needs_review:"需人工确认",rejected:"已拦截，不建议采纳",error:"生成失败"};

  function checkField(text,checked=false){
    const label=element("label","","check"),input=element("input","");
    input.type="checkbox";input.checked=checked;label.append(input,element("span",text));
    return {label,input};
  }
  function beginJob(id=""){
    state.activeJob=id;state.busy=true;ui.controls();ui.poll();
  }
  function previewPlan(plan){
    const refining=plan.action==="refine",provider=plan.provider;
    const selected=plan.target_pages.filter(p=>p.selected);
    const counts=new Map();
    for(const p of plan.target_pages)for(const s of p.skipped)counts.set(s.reason,(counts.get(s.reason)||0)+1);
    const request={id:state.pid,plan_id:plan.plan_id,snapshot:plan.snapshot,action:plan.action,request_id:env.crypto.randomUUID()};
    let consent;
    modal(refining?"精修范围预览":"重绘范围预览",!selected.length?"关闭":refining?"生成候选":"确认重绘",async()=>{
      if(!selected.length)return;
      if(provider.is_cloud){
        if(!consent.checked)throw Error("请先勾选「确认发送至云端」");
        request.cloud_confirm={confirmed:true,plan_id:plan.plan_id,snapshot:plan.snapshot,
          endpoint_host:provider.endpoint_host,max_calls:provider.max_calls};
      }
      const result=await api("run",request);
      beginJob(result.job_id);
    });
    $("modal").classList.add("memoryDialog");
    const scope=refining?selected.length+" 页 · "+selected.reduce((n,p)=>n+p.targets.length,0)+" 框 · 最多 "+provider.max_calls+" 次调用":
      "重绘 "+selected.length+" 页 · 跳过 "+(plan.target_pages.length-selected.length)+" 页";
    $("fields").append(element("div",scope+" · "+engineLabels[provider.backend],"planSummary"));
    if(counts.size)note("跳过原因　"+[...counts].map(([k,n])=>(skipLabels[k]||k)+" "+n).join(" · "));
    if(!selected.length){note("当前范围没有需要处理的内容。");return}
    note(selected.map(p=>p.name+(refining?"（"+p.targets.length+" 框）":"")).join("、"));
    note(refining?"仅生成候选，不会自动替换原译。":"仅根据已保存的文字框重新生成译图，每页新建一个版本。");
    if(provider.is_cloud){
      note("发送至 "+provider.endpoint_host+"，可能产生费用。以下为逐框发送内容。");
      $("fields").append(element("pre",JSON.stringify(provider.send_preview,null,2),"sendPreview"));
      const field=checkField("确认发送至云端");
      consent=field.input;$("fields").append(field.label);
    }
  }
  function candidateColumn(title,value,issues){
    const col=element("section","");
    col.append(element("small",title),element("p",value||"—"));
    for(const issue of issues||[])col.append(element("p",issue.message,"issue"));
    return col;
  }
  function compareCandidates(jobId,items){
    const pending=items.filter(c=>!c.decision);
    if(!pending.length){toast("没有待采纳的候选");return}
    const names=[...new Set(pending.map(c=>c.name))];
    const checks=new Map();
    let visible=[],request;
    modal("逐框核对候选","采纳选中项并渲染",async()=>{
      const ids=visible.filter(c=>checks.get(c.candidate_id).checked).map(c=>c.candidate_id);
      const name=visible[0].name;
      if(!request||request.name!==name||JSON.stringify(request.candidate_ids)!==JSON.stringify(ids)){
        request={id:state.pid,job_id:jobId,name,revision:visible[0].revision,candidate_ids:ids,request_id:env.crypto.randomUUID()};
      }
      await api("apply",request);
      await ui.refresh(name);
      toast(ids.length?"已采纳 "+ids.length+" 框并渲染":"已拒绝本页候选，未新增版本");
      const rest=pending.filter(c=>c.name!==name);
      if(rest.length)compareCandidates(jobId,rest);
    });
    $("modal").classList.add("compareDialog");
    const picker=choose("选择页面（按页提交）",names.map(n=>[n,n]),names.includes(state.nameNow)?state.nameNow:names[0]);
    note("仅预选规则判定改善的候选，请核对语义。提交后本页未选项将被拒绝，全部不选则保留原版。");
    const list=element("div","");$("fields").append(list);
    function drawCandidates(){
      list.replaceChildren();
      visible=pending.filter(c=>c.name===picker.value);
      for(const c of visible){
        const card=element("article","","candidateCard "+c.status);
        const {label,input}=checkField("第 "+(c.index+1)+" 框 · "+candidateLabels[c.status]+" · "+c.reason,
          checks.get(c.candidate_id)?.checked??(c.status==="improved"));
        input.disabled=c.status==="rejected"||c.status==="error";
        checks.set(c.candidate_id,input);
        const grid=element("div","","candidateGrid");
        grid.append(candidateColumn("原文",c.ja),candidateColumn("原译",c.old_zh,c.old_issues),
                    candidateColumn("候选译文",c.candidate_zh,c.new_issues));
        card.append(label,grid);list.append(card);
      }
    }
    picker.onchange=drawCandidates;drawCandidates();
  }
  async function getCandidates(jobId){
    if(state.dirty)return toast("请先保存本页修改");
    const project=state.pid;
    const data=await api("candidates?"+new URLSearchParams({id:state.pid,job_id:jobId}));
    if(project===state.pid)compareCandidates(jobId,data.candidates);
  }
  function run(action){
    if(state.dirty)return toast("请先保存本页修改");
    const batch=action==="auto";
    modal(batch?"批量处理":action==="refine"?"精修本页待复核框":action==="ocr"?"识别本页":"翻译本页","开始处理",async()=>{
      const selected=choice?.value||action;
      const body={id:state.pid,name:batch?"":state.nameNow,action:selected};
      if(selected==="refine"||selected==="rerender"){
        if(selected==="refine")body.mode=ai.value;
        else body.backend=inpaint.value;
        const plan=await api("plan",body);
        if($("modal").open&&state.pid===body.id)previewPlan(plan);
        return;
      }
      if(batch&&state.pages.every(p=>statusOK(p.status)))throw Error("当前项目没有待处理页");
      await api("run",{...body,ocr:ocr?.value,mode:ai?.value,backend:inpaint?.value||$("backend").value});
      beginJob();
    });
    const choice=batch?choose("处理范围",[["auto","识别并补译待处理页"],["ocr","仅重新识别待处理页"],
      ["refine","精修待复核框（先预览再采纳）"],["rerender","仅重新渲染（切换修图方式/更新成图）"]],"auto"):null;
    const ocr=batch||action==="ocr"?choose("文字识别",[["mit","漫画 OCR · 本机模型"],["vlm","视觉大模型 OCR · 手写体专用"],["winrt","Windows 日语 OCR"]],"mit"):null;
    const localMode=state.memoryState?.local===true?"openvino":"qwen_offline";
    const engines=[["qwen_offline","本地 Qwen · Ollama"],["deepseek","云端 API（默认 DeepSeek / OpenAI 兼容）"],["openvino","本地 Qwen · OpenVINO"]];
    if(action!=="refine")engines.push(["hybrid","混合 · 云端优先"]);
    const ai=action!=="ocr"?choose("翻译服务",engines,localMode):null;
    const inpaint=batch?choose("修图方式",[["median","快速 · 自适应擦除"],["lama","精细 · LaMa 修复"]],$("backend").value||"median"):null;
    const help=element("p","","note");$("fields").append(help);
    function update(){
      const v=choice?.value||action,refining=v==="refine",rendering=v==="rerender";
      $("submit").textContent=refining||rendering?"预览范围":"开始处理";
      if(ocr)ocr.field.hidden=refining||rendering;
      if(inpaint)inpaint.field.hidden=refining||v==="ocr";
      if(ai){
        ai.field.hidden=rendering||v==="ocr";
        for(const opt of ai.children)if(opt.value==="hybrid")opt.disabled=opt.hidden=refining;
        if(refining&&ai.value==="hybrid")ai.value=localMode;
      }
      help.textContent=rendering?"跳过未处理页和最新成图。不会调用 OCR 或翻译服务。":
        v==="ocr"?"重新识别会替换所选页的框和译文，旧版本可恢复。"+
          (ocr?.value==="vlm"?"\n手写体 OCR 默认使用本机 Ollama 视觉模型（qwen3.5:4b），也可在 ai/config.json 的 vlm_ocr 中配置兼容云端 VLM。":""):
        (refining?"只为未确认、未保护的待复核译文生成候选，不自动替换。":
          batch?"已完成页自动跳过。":"重新翻译本页所有未勾选保留原文的框，包括受精修保护的框。")+
        "\n本书使用「"+state.memoryState.memory.style+"」。选择云端服务可能发送对白、前文、相关备注和术语，并产生费用。"+
        "\n如需切换其他本地模型或 OpenAI 兼容云端服务，请编辑 ai/config.json 与 .env 后重启（详见 ai/README.md）。"+
        (ocr?.value==="vlm"&&!refining?"\n手写体 OCR 默认使用本机 Ollama 视觉模型（qwen3.5:4b），也可在 ai/config.json 的 vlm_ocr 中配置兼容云端 VLM。":"")+
        (state.memoryState.local?"":"\nOpenVINO 需先配置本地模型。");
    }
    if(choice)choice.onchange=update;
    if(ocr)ocr.onchange=update;
    update();
  }
  $("refine").onclick=()=>run("refine");
  $("candidates").onclick=()=>getCandidates(localStorage.getItem(candidateKey()));
  $("ocr").onclick=()=>run("ocr");$("translate").onclick=()=>run("translate");$("batch").onclick=()=>run("auto");
  $("cancel").onclick=()=>api("cancel",state.activeJob?{job_id:state.activeJob}:{});

  return {modal,note,run,importTerms,replaceTerms,getCandidates};
}
