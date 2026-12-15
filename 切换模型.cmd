@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
echo ====================================
echo   羊驼模型切换（仅本机生效，不影响手机端）
echo ====================================
echo.
echo 当前模型:
if exist llm_model.txt (type llm_model.txt) else echo   默认 gemma4:12b（未配置）
echo.
echo 可选模型示例: llama3.2 （轻量2GB) / llama3.1:8b / gemma4:12b （当前默认）
echo 提示: 切换前确保已 ollama pull 对应模型，否则打分将失败。
echo.
set /p M=输入模型名（留空直接回车=恢复默认 gemma4:12b）: 
if "%M%"=="" (del llm_model.txt 2>nul & echo 已恢复默认 gemma4:12b) else (echo %M%> llm_model.txt & echo 已切换为 %M%)
echo.
echo 下次运行 推送数据含LLM.cmd 即生效。
pause