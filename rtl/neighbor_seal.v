// 邻障密封钩：甲路点亮故障提示的同一时间窗内，裁定乙路边沿戳记的去留。
//   seal_mode = 1（密封不动 / neighbor_seal）：乙路戳记维持故障前的原值，
//       窗口内新沿不记；甲路故障不得把乙路戳记抹掉。
//   seal_mode = 0（被串清零 / neighbor_bleed）：乙路戳记在窗口内对外归零，
//       故障发生前乙路的旧戳记不得残留；窗口结束后从零重数。
// 窗口由甲路故障提示电平 a_fault_window 给出（顶层接 fault_sticky 的 sticky）。
// 两路各自无故障干净推进时，本钩只是逐拍照常数乙路抬升，与甲路旁听数据分开；
// 这条原有规矩不随口径切换改变。本模块为带异步复位的时序寄存器，综合不留锁存。
module neighbor_seal (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       enable,
    input  wire       b_level,        // 乙路电平（顶层接 pwm_n）
    input  wire       a_fault_window, // 甲路故障提示窗（顶层接 sticky）
    input  wire       seal_mode,      // 1=密封不动；0=被串清零
    output reg  [7:0] b_stamp,        // 乙路边沿戳记（只数 0→1 的抬升）
    output reg        b_frozen,       // 本拍处于密封保持
    output reg        b_wiped         // 本拍处于被串清零
);
    reg prev;
    reg primed;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            prev     <= 1'b0;
            primed   <= 1'b0;
            b_stamp  <= 8'd0;
            b_frozen <= 1'b0;
            b_wiped  <= 1'b0;
        end else if (enable) begin
            if (a_fault_window) begin
                if (seal_mode) begin
                    // 密封不动：戳记保持故障前原值，不记窗口内的新沿。
                    b_frozen <= 1'b1;
                    b_wiped  <= 1'b0;
                    prev     <= b_level; // 跟踪电平，窗口结束后不补记
                    primed   <= 1'b1;
                end else begin
                    // 被串清零：对外归零，故障前旧戳记不得残留。
                    b_stamp  <= 8'd0;
                    b_frozen <= 1'b0;
                    b_wiped  <= 1'b1;
                    prev     <= b_level;
                    primed   <= 1'b1;
                end
            end else begin
                b_frozen <= 1'b0;
                b_wiped  <= 1'b0;
                if (!primed) begin
                    prev   <= b_level; // 使能后第一拍只取基准，不计沿
                    primed <= 1'b1;
                end else if (b_level && !prev) begin
                    b_stamp <= b_stamp + 8'd1;
                    prev    <= b_level;
                end else begin
                    prev <= b_level;
                end
            end
        end
    end
endmodule
