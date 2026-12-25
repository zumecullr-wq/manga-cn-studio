const messages={
  409:"数据已变更，请刷新后重试",
  413:"文件或请求超过大小限制",
  423:"后台任务进行中，请稍后重试",
  503:"所需的本地组件或服务暂不可用"
};

export function createApi(env){
  async function request(path,body,raw=false){
    const options={headers:{"X-Studio":"local"}};
    if(body!==undefined){
      options.method="POST";
      options.headers["Content-Type"]=raw?"application/octet-stream":"application/json";
      options.body=raw?body:JSON.stringify(body);
    }
    const response=await env.fetch("/api/"+path,options);
    if(!response.ok){
      let data;
      try{data=await response.json()}catch{data={}}
      const error=new Error(data?.error||messages[response.status]||"操作失败（"+response.status+"）");
      throw Object.assign(error,{status:response.status,code:data?.code,missing:data?.missing,retryable:data?.retryable});
    }
    return response;
  }
  async function api(path,body,raw){
    return (await request(path,body,raw)).json();
  }
  async function download(path){
    const response=await request(path);
    const file=response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/);
    return {file:file?.[1],blob:await response.blob()};
  }
  let timer,sequence=0;
  async function poll(jobId,update){
    const current=++sequence;
    env.clearTimeout(timer);
    const job=await api(jobId?"job?job_id="+encodeURIComponent(jobId):"job");
    if(current!==sequence)return;
    await update(job);
    if(job.busy&&current===sequence)timer=env.setTimeout(()=>poll(job.job_id,update),650);
  }
  return {api,download,poll};
}
