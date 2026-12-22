# 在 1Panel 运行仿真演示

适用于 1Panel 的 Docker Compose 和 OpenResty。容器运行六轴仿真与本地指令解析。USB 从臂、API 密钥和本机录制留在操作电脑。

1. 把仓库放到服务器的独立项目目录。将 `SO101_ORIGIN` 配为用户打开的完整网址，例如 `https://demo.example.com`。使用非标准端口时，把端口也写入网址。
2. 在 1Panel 的容器编排中选择 `deploy/compose.yaml`，添加环境变量 `SO101_ORIGIN`，启动并确认健康检查通过。默认上游绑定在服务器本机 `127.0.0.1:18766`。
3. 在网站中添加该域名的反向代理，转发到上游。保留客户端的 `Host`，例如 `proxy_set_header Host $http_host;`。外部访问配置 HTTPS，再按评审所需配置网站访问范围。若 OpenResty 与上游不在同一网络，先从 OpenResty 所在环境确认上游可达。 [1Panel 反向代理说明](https://1panel-dev.github.io/docs/v2/user_manual/websites/website_create/)
4. 从浏览器打开网址，确认页面显示「云端仿真」，输入「夹爪张开一点」，预览、启用并执行，核对读数变化。这个演示实例只有一台虚拟机械臂，多个访客操作时会共享同一设备。

本机模式仍使用仓库根目录的 [Windows 启动说明](../README.md)。

## 共用已有网站的 IP 和端口

若服务器已有 HTTP 站点，可将 `SO101_ORIGIN` 设为 `http://服务器的公网IP`，在原站点添加独立反向代理路径。代理地址末尾的 `/` 会让 OpenResty 去掉请求的 `/so101/` 前缀。浏览器从 `http://服务器的公网IP/so101/` 打开演示。

```nginx
location /so101/ {
    proxy_pass http://127.0.0.1:18766/;
    proxy_set_header Host $http_host;
}
```
